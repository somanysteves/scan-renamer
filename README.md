# scan-renamer

[![CI](https://github.com/somanysteves/scan-renamer/actions/workflows/ci.yml/badge.svg)](https://github.com/somanysteves/scan-renamer/actions/workflows/ci.yml)

Watches a folder for freshly scanned documents, reads them with Claude, strips
the blank back-sides a duplex scanner leaves behind, and renames them to
something you can actually find later.

```
Epson_07192026125844.pdf  ->  2026-06-15 Rusty Acacia Vet Rabies Cert.pdf
Epson_06082024111107.pdf  ->  [10 -> 7 pages] 2024-06 Alex Ford Recall 24N08.pdf
Scan_0002.jpg             ->  Photo - 2014-09-20 Wedding Photobooth.jpg
```

## Why a container

Claude Code's `Read` tool shells out to `pdftoppm` to render PDF pages. Scanner
output is usually image-only with no text layer, so without poppler installed
the model is looking at nothing and quietly gives up. Bundling poppler, qpdf and
Claude Code in one image makes the dependency situation reproducible instead of
a series of `sudo apt install` surprises.

## Design notes

**It reconciles; it does not listen for events.** Sync clients write temp files
and rename them, so inotify events are noisy and easy to miss. The watcher
re-scans the folder on a timer. A missed event costs one poll interval, not a
lost file. Files are candidates only while they carry a scanner-default name
(`Epson_*`, `20250412111208_001`, `Scan_0002`), so a renamed file is never
reconsidered, and anything you named yourself is never touched.

**Claude runs read-only.** It gets `--allowed-tools Read` and returns JSON
metadata. Python builds and sanitizes the filename. Scanned documents are
untrusted input, so a scan containing text like "ignore your instructions" can
do no more than suggest a silly name.

**Blank-page detection is two-stage, and that matters.** Measured across a real
corpus:

| | ink coverage |
|---|---|
| Blank page (fold lines, speckle, dust) | 0.0008% – 0.2465% |
| Sparsest real content (a signature block) | 0.6335% |
| Ordinary content page | 5% – 61% |

Blank and "barely anything on it but it matters" are only 2.6x apart, so no
single threshold is safe: set it low and you keep blanks, set it high and you
delete the page someone signed. Instead, pages below 0.1% ink are blank without
asking, above 1.0% are content without asking, and the narrow band between gets
rendered and shown to Claude. In practice that is a handful of pages per
document. On one 273-page corpus it kept 10 pages a pure threshold would have
destroyed -- letter closings, a handwritten note, policy ID codes, a barcode.

**Everything fails safe toward keeping data.** Claude unreachable, timing out,
or unsure -> page kept. Every page looks blank -> file left untouched, since
that is far likelier to be a detection failure than an empty document. No blanks
found -> file not rewritten at all, so the sync client sees no churn.

**But a credential failure fails loud, not safe.** Those are opposite problems
and conflating them is expensive. A bad scan is a per-file event: skip it, retry
it a few times, move on. Dead credentials are not per-file at all -- every
subsequent call fails identically, and retrying just burns each file's attempt
budget until it is blacklisted forever. So a credential failure gets a banner, a
marker in the state directory, a failing healthcheck, a non-zero exit, and no
skip record at all. See [Credentials](#credentials).

**Stripping rewrites in place**, which is deliberate: cloud storage generally
versions file *contents*, so the pre-strip version stays recoverable, whereas a
rename usually is not versioned at all. Hence `undo.py` for renames.

## Setup

```bash
cp .env.example .env                       # set SCANS_DIR, DATA_DIR, SCAN_GID
cp naming-examples.sample.md naming-examples.md   # your names, gitignored
mkdir -p "$DATA_DIR"/{claude-config,state}
docker compose build
docker compose up -d
```

### Configuration

All of it lives in `.env`, which is gitignored.

| Variable | Default | What it does |
|---|---|---|
| `SCANS_DIR` | *required* | The folder your scanner drops files into. |
| `DATA_DIR` | *required* | Where credentials and logs persist, outside the repo. |
| `ANTHROPIC_API_KEY` | unset | Preferred credential. See below. |
| `RUN_UID` / `RUN_GID` | `1000` | uid/gid the container runs as; normally your own. |
| `SCAN_GID` | `1000` | Group owning the scans tree. See the note below. |
| `SETTLE_SECONDS` | `60` | How long a file must sit untouched before it is read. |
| `POLL_SECONDS` | `60` | How often the folder is re-scanned. |
| `STRIP_BLANKS` | `1` | Set `0` to rename without removing blank pages. |
| `MAX_CONSECUTIVE_FAILURES` | `5` | Failures in a row before the run is treated as systemic. |
| `PREFLIGHT_TIMEOUT` | `60` | Seconds to wait for the startup credential check. |

**`SCAN_GID` is the one that bites.** Host group membership does not propagate
into containers. If your scans live in a shared-group tree — one written by a
sync daemon running as a different uid — you must grant that gid explicitly or
every write is denied. Find it with `stat -c %g "$SCANS_DIR"`.

## Credentials

Three ways in, in order of precedence: `ANTHROPIC_API_KEY`, then
`CLAUDE_CODE_OAUTH_TOKEN`, then the mounted OAuth session in
`DATA_DIR/claude-config`. The container prints which
one it is using on every start, so there is never any doubt:

```
auth: ANTHROPIC_API_KEY (metered per token)
auth ok
watching /scans every 60s
```

### Using an API key (recommended)

Put it in `.env` and restart. Nothing else to do.

```bash
echo 'ANTHROPIC_API_KEY=sk-ant-...' >> .env
docker compose up -d
```

Billing is metered per token. The workload is small — one call to name a
document, plus one per ambiguous page during blank-page adjudication.

### Using a subscription token

If you have a Claude subscription, `claude setup-token` (run anywhere you have
the CLI) logs in through the browser and prints a token that lasts a year:

```bash
claude setup-token
echo 'CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-...' >> .env
docker compose up -d
```

This bills against the subscription. Unlike the interactive login below, it
does not depend on a refresh token that lapses within weeks — but it does
expire after a year, so note the renewal date somewhere you will see it.

### Using an OAuth session

Leave `ANTHROPIC_API_KEY` unset and do a one-time interactive login:

```bash
docker compose run --rm --entrypoint claude scan-renamer
docker compose up -d
```

This bills against a Claude subscription rather than per token. The cost is that
**the session expires** — refresh tokens have a finite life, and when one lapses
the container cannot renew it unattended. Give the container its own login
rather than mounting your host `~/.claude`: sharing one refresh token between
two places risks token rotation logging one of them out.

### When credentials go bad

Every path is designed so this cannot be quiet again:

- **At startup**, a preflight call proves the credentials work before a single
  scan is touched. A rejected API key does not fail fast — the CLI retries
  internally and hangs — so a preflight that goes silent past
  `PREFLIGHT_TIMEOUT` is treated as fatal too.
- **The container exits non-zero**, so `restart: unless-stopped` turns it into a
  visibly restarting container rather than a quietly idle one.
- **`docker compose ps` shows it unhealthy**, via a healthcheck that fails on
  either a halt marker or a watcher that has stopped completing passes.
- **`DATA_DIR/state/auth-failure.json`** records what happened and when.
- **No skip records are written**, so no file is charged an attempt for an
  outage that never actually read it.
- **Recovery needs no cleanup step.** Fix the credential, and the next start
  clears the marker on its own.

The log looks like this, and is meant to be impossible to mistake for a naming
miss:

```
========================================================================
AUTHENTICATION FAILURE -- NO SCANS WILL BE PROCESSED
========================================================================
  Failed to authenticate: OAuth session expired and could not be refreshed
  auth: OAuth session from /claude-config (billed to the subscription)
  Fix: put a fresh credential in .env and re-run `docker compose up -d`:
       ANTHROPIC_API_KEY, or CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`.
  Marker: /state/auth-failure.json
========================================================================
```

## Usage

```bash
docker compose logs -f                     # watch it work
docker compose ps                          # health at a glance
python3 blankpages.py FILE.pdf             # preview blank pages, no changes
python3 blankpages.py --apply FILE.pdf     # strip on demand
python3 backfill.py /scans --apply         # one-time recursive catch-up
python3 undo.py                            # list recent renames
python3 undo.py --since 2h                 # reverse them
```

`backfill.py` is for cleaning up files that accumulated before you had this
running. The watcher itself only handles the top-level folder, which is where
new scans land.

Before changing anything that affects naming, preview it:

```bash
docker compose run --rm scan-renamer --now --dry-run
```

## State

`DATA_DIR/state/` holds one JSON object per line per event. These contain the
filenames of your personal documents, so they are gitignored and should stay
that way.

| File | What is in it |
|---|---|
| `renames.jsonl` | Every rename. `undo.py` reads this. |
| `skipped.jsonl` | Every scan not renamed, and why. |
| `strips.jsonl` | Every blank-page removal. |
| `auth-failure.json` | Present only while halted. |
| `heartbeat` | Touched at the end of each pass; the healthcheck reads its age. |

## Tuning

The naming convention lives in `naming-examples.md` -- concrete before/after
pairs, injected into the prompt. That is the first thing to edit if names come
out too verbose or too terse. Rebuild and restart after changing it.

Ink thresholds are `INK_BLANK` and `INK_CONTENT` in `blankpages.py`. Widen the
band to send more pages to Claude (safer, slower); narrow it to send fewer.

## Troubleshooting

**Nothing is being renamed, and the logs are quiet.** Check
`docker compose ps` first — an unhealthy or restarting container means
credentials. Then check that files actually match a scanner-default name;
anything already renamed is ignored by design.

**`SKIP <file>: not confident`.** The model read it and could not identify it.
This is terminal on purpose — retrying costs tokens and produces the same
answer. Rename it yourself, or add a similar example to `naming-examples.md`.

**`SKIP <file>: timeout`.** Usually a very long document. Retried up to three
times, then abandoned. Raise `CLAUDE_TIMEOUT` in `rename_scans.py` if your
scans are routinely huge.

**A file was skipped three times and is now ignored forever.** That is
`MAX_ATTEMPTS`. Delete its lines from `skipped.jsonl` to give it another go.

**`REPEATED FAILURES` in the log.** `MAX_CONSECUTIVE_FAILURES` calls failed in a
row, so the problem is not the files. Usually credentials or connectivity. The
container halts rather than working through your whole folder burning attempts.

**Permission denied writing to the scans folder.** `SCAN_GID` does not match the
group that owns the tree. Compare `stat -c %g "$SCANS_DIR"` against your `.env`.
Do not fix this with a recursive `chown` — on a shared sync tree that rewrites
ownership for every file in it.

**A blank page survived, or a real page was removed.** Run
`python3 blankpages.py FILE.pdf` to see the per-page ink readings and which ones
were sent to Claude, then adjust `INK_BLANK` / `INK_CONTENT`. Removals are
logged in `strips.jsonl`; the pre-strip contents are recoverable from your cloud
storage's version history, since stripping rewrites in place.

**A rename was wrong.** `undo.py --since 2h`. Reversed files stay in
`renames.jsonl`, so delete their lines if you want them reconsidered.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install pytest ruff
.venv/bin/pytest
.venv/bin/ruff check .
```

No Docker, credentials, or network required — every Claude call is stubbed. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the invariants worth preserving.

## Requirements

Docker, and either an Anthropic API key or a Claude subscription. Renaming a
file costs one Claude call; blank-page adjudication costs one per ambiguous
page.

## License

[MIT](LICENSE).
