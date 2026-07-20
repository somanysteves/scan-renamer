# scan-renamer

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

**Stripping rewrites in place**, which is deliberate: cloud storage generally
versions file *contents*, so the pre-strip version stays recoverable, whereas a
rename usually is not versioned at all. Hence `undo.py` for renames.

## Setup

```bash
cp .env.example .env                       # set SCANS_DIR, DATA_DIR, SCAN_GID
cp naming-examples.sample.md naming-examples.md   # your names, gitignored
mkdir -p "$DATA_DIR"/{claude-config,state}
docker compose build

# one-time interactive login, writes to DATA_DIR/claude-config
docker compose run --rm --entrypoint claude scan-renamer

docker compose up -d
```

Give the container its own Claude login rather than mounting your host
`~/.claude`: sharing one OAuth refresh token between two places risks token
rotation logging one of them out.

## Usage

```bash
docker compose logs -f                     # watch it work
python3 blankpages.py FILE.pdf             # preview blank pages, no changes
python3 blankpages.py --apply FILE.pdf     # strip on demand
python3 backfill.py /scans --apply         # one-time recursive catch-up
python3 undo.py                            # list recent renames
python3 undo.py --since 2h                 # reverse them
```

`backfill.py` is for cleaning up files that accumulated before you had this
running. The watcher itself only handles the top-level folder, which is where
new scans land.

## Tuning

The naming convention lives in `naming-examples.md` -- concrete before/after
pairs, injected into the prompt. That is the first thing to edit if names come
out too verbose or too terse. Rebuild and restart after changing it.

Ink thresholds are `INK_BLANK` and `INK_CONTENT` in `blankpages.py`. Widen the
band to send more pages to Claude (safer, slower); narrow it to send fewer.

## Requirements

Docker, and a Claude subscription or API access. Renaming a file costs one
Claude call; blank-page adjudication costs one per ambiguous page.
