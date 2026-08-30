# Contributing

## Getting set up

```bash
python3 -m venv .venv
.venv/bin/pip install pytest ruff
.venv/bin/pytest
.venv/bin/ruff check .
```

The tests need no Docker, no credentials, and no network. Every Claude call is
stubbed — if a test of yours reaches the real API, it is testing the wrong
thing.

## What CI enforces

`ruff check .` and `pytest` on Python 3.11, 3.12 and 3.13, plus a Docker build
and a check that a container with no credentials exits non-zero with a banner.
3.11 is the one that matters: it is what Debian bookworm ships, which is what
the image runs.

Formatting is deliberately **not** enforced. `ruff format` over the existing
modules rewrites several hundred lines of otherwise-untouched code, which would
bury real changes in `git blame`. Format new files as you like; if you want to
reformat an old one, do it in a commit that does nothing else.

## The rules that matter

**Failing safe and failing loud are different problems.** A doubtful blank page
is kept, a scan that cannot be read is left alone, a bad reply is retried — all
correct. But a credential failure is not a per-file problem, and treating it as
one is how this project silently stopped naming anything for eleven days while
the folder still churned. `claude_cli.AuthFailure` exists to be propagated, not
caught. If you add a `try` block around anything that can reach Claude, re-raise
it explicitly before the general handler.

**Claude only ever reads.** It is invoked with `--allowed-tools Read` and hands
back JSON; Python builds and sanitises every filename. Scanned documents are
untrusted input, so a scan containing "ignore your previous instructions" must
never be able to do more than suggest a silly name. Do not give the model a tool
that can write.

**Nothing is destroyed that cannot be recovered.** Renames are appended to
`renames.jsonl` so `undo.py` can reverse them. Blank-page stripping rewrites in
place on purpose, because cloud storage versions file *contents* and a rename is
usually not versioned at all. If you add an operation that loses information,
add its undo in the same change.

**The watcher reconciles; it does not listen.** It looks for files that still
carry a scanner-default name. That is what makes it idempotent, self-healing
after a missed event, and incapable of touching a file you named yourself. Do
not replace it with inotify.

## Testing

New behaviour needs a test. Prefer one that states the rule in its name —
`test_a_credential_failure_is_not_absorbed_as_keep_the_page` — over one named
after the function it calls.

Fixtures live in `tests/conftest.py`. `sandbox` gives you throwaway scan and
state directories with the module globals already redirected.

For anything touching the failure taxonomy, build the fixture from a real
captured CLI envelope rather than an invented one. `tests/test_claude_cli.py`
has the shapes.

## Things to be careful with

- **Never commit `.env`, `naming-examples.md`, or any `*.jsonl`.** They contain
  credentials, real household names, and the filenames of medical and financial
  documents. All are gitignored; keep it that way.
- **Do not print the API key**, including in error paths. There is a test for
  this.
- Changing `naming-examples.md` changes every future filename. Preview with
  `rename_scans.py --now --dry-run` before letting it loose.
