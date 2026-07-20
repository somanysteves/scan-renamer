#!/usr/bin/env python3
"""Convert already-named files from subject-first to date-first.

    Rusty 2025-04-15 Acacia Vet Invoice 195752.pdf
 -> 2025-04-15 Rusty Acacia Vet Invoice 195752.pdf

This is pure string surgery -- it does not read the documents and does not call
Claude. It only touches files that already match the subject-first shape
"<Word> <date> <rest>", so anything it cannot parse confidently is left alone
and reported. Photos (already dateless) are skipped.

Renames go into the same renames.jsonl the watcher uses, so undo.py reverses
these exactly like any other rename.
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SCAN_DIR = Path(os.environ.get("SCAN_DIR", "/scans"))
STATE_DIR = Path(os.environ.get("STATE_DIR", "/state"))
LOG_FILE = STATE_DIR / "renames.jsonl"

# "<Subject> <YYYY-MM[-DD]> <the rest>" -- subject is one or two capitalised
# words, which covers single first names and two-word names alike.
SUBJECT_FIRST = re.compile(
    r"^(?P<subject>[A-Z][\w&'-]*(?: [A-Z][\w&'-]*)?)"
    r"\s+(?P<date>\d{4}-\d{2}(?:-\d{2})?)"
    r"\s+(?P<rest>.+)$"
)
ALREADY_DATE_FIRST = re.compile(r"^\d{4}-\d{2}(-\d{2})?\s")


def plan(scan_dir: Path, recurse: bool):
    it = scan_dir.rglob("*") if recurse else scan_dir.iterdir()
    moves, leave = [], []
    for p in sorted(it):
        if not p.is_file() or p.name.startswith("."):
            continue
        stem = p.stem
        if ALREADY_DATE_FIRST.match(stem) or stem.startswith("Photo -"):
            continue  # already correct, or a dateless photo
        m = SUBJECT_FIRST.match(stem)
        if not m:
            leave.append(p)
            continue
        new = f"{m['date']} {m['subject']} {m['rest']}{p.suffix}"
        if new != p.name:
            moves.append((p, p.with_name(new)))
    return moves, leave


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true",
                    help="actually rename (default is a preview)")
    ap.add_argument("--recurse", action="store_true",
                    help="recurse into subfolders")
    args = ap.parse_args()

    moves, leave = plan(SCAN_DIR, args.recurse)

    if leave:
        print(f"{len(leave)} file(s) left alone (no subject-first pattern):")
        for p in leave[:20]:
            print(f"    {p.name}")
        if len(leave) > 20:
            print(f"    ... and {len(leave) - 20} more")
        print()

    if not moves:
        print("nothing to migrate")
        return 0

    print(f"{len(moves)} file(s) to migrate:\n")
    for src, dst in moves:
        print(f"  {src.name}\n  -> {dst.name}\n")

    if not args.apply:
        print("preview only -- re-run with --apply to rename")
        return 0

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    done = 0
    with LOG_FILE.open("a") as log:
        for src, dst in moves:
            if dst.exists():
                print(f"  SKIP (target exists): {dst.name}")
                continue
            try:
                src.rename(dst)
            except OSError as e:
                print(f"  FAIL {src.name}: {e}")
                continue
            log.write(json.dumps({
                "old": src.name, "new": dst.name, "migration": True,
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }) + "\n")
            done += 1
    print(f"\nmigrated {done} file(s); undo.py --since 1h reverses this")
    return 0


if __name__ == "__main__":
    sys.exit(main())
