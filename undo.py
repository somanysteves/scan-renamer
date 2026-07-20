#!/usr/bin/env python3
"""Reverse renames made by rename_scans.py.

  undo.py                 show the most recent renames
  undo.py --last 5        undo the 5 most recent renames
  undo.py --since 1h      undo everything renamed in the last hour (or 30m, 2d)
  undo.py --all           undo every rename still on disk

Only reverses a rename if the new name is still present and the old name is
free, so it is safe to run twice and safe after you have moved files yourself.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCAN_DIR = Path(os.environ.get("SCAN_DIR", "/scans"))
BASE = Path(os.environ.get("STATE_DIR", "/state"))
# The watcher and backfill run in the container and log to state/, while the
# early host-run migration logged to the parent directory. Read both, or undo
# silently covers only a fraction of the renames.
LOG_FILES = [BASE / "state" / "renames.jsonl", BASE / "renames.jsonl"]

# Records written inside the container carry container paths.
CONTAINER_ROOT = "/scans"


def resolve_dir(rec) -> Path:
    """Map a logged directory onto the host filesystem.

    Records come from three places with three conventions: no "dir" at all
    (root-folder watcher), an absolute container path like /scans/Invoices, or a
    path already relative to the scans root.
    """
    d = rec.get("dir")
    if not d:
        return SCAN_DIR
    if d == CONTAINER_ROOT:
        return SCAN_DIR
    if d.startswith(CONTAINER_ROOT + "/"):
        return SCAN_DIR / d[len(CONTAINER_ROOT) + 1:]
    p = Path(d)
    return p if p.is_absolute() and p.exists() else SCAN_DIR / d


def load():
    out = []
    for log in LOG_FILES:
        if not log.exists():
            continue
        for line in log.read_text().splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "old" in r and "new" in r:
                r["_dir"] = resolve_dir(r)
                out.append(r)
    out.sort(key=lambda r: r.get("ts", ""))
    return out


def parse_since(text):
    m = re.fullmatch(r"(\d+)([mhd])", text.strip(), re.I)
    if not m:
        sys.exit(f"bad --since value: {text!r} (use e.g. 30m, 2h, 1d)")
    n, unit = int(m.group(1)), m.group(2).lower()
    delta = {"m": timedelta(minutes=n), "h": timedelta(hours=n), "d": timedelta(days=n)}
    return datetime.now(timezone.utc) - delta[unit]


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--last", type=int, metavar="N")
    g.add_argument("--since", metavar="DURATION")
    g.add_argument("--all", action="store_true")
    args = ap.parse_args()

    records = load()
    if not records:
        print("no renames logged yet")
        return 0

    if args.last:
        targets = records[-args.last:]
    elif args.since:
        cutoff = parse_since(args.since)
        targets = [
            r for r in records
            if r.get("ts") and datetime.fromisoformat(r["ts"]) >= cutoff
        ]
    elif args.all:
        targets = records
    else:
        print(f"{len(records)} rename(s) logged. Most recent:\n")
        for r in records[-15:]:
            rel = r["_dir"].name if r["_dir"] != SCAN_DIR else "."
            print(f"  {r.get('ts', '?')}  [{rel}]\n    {r['new']}\n    was: {r['old']}\n")
        print("Re-run with --last N, --since 2h, or --all to reverse.")
        return 0

    undone = 0
    for r in reversed(targets):
        d = r["_dir"]
        new, old = d / r["new"], d / r["old"]
        if not new.exists():
            print(f"  skip (gone):     {r['new']}")
            continue
        if old.exists():
            print(f"  skip (occupied): {r['old']}")
            continue
        new.rename(old)
        print(f"  {r['new']}  ->  {r['old']}")
        undone += 1

    print(f"\nreversed {undone} of {len(targets)}")
    if undone:
        print("Note: rename_scans.py will not re-process these -- they are still "
              "in the log. Delete their lines from renames.jsonl to retry them.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
