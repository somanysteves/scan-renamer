#!/usr/bin/env python3
"""One-time cleanup: strip blank pages and rename every scanner-named file
under the given folders, recursively.

The live watcher only handles the root folder, which is where new scans land.
This is the catch-up pass for everything that accumulated in subfolders before
the automation existed.

    backfill.py /scans                 preview everything (no changes)
    backfill.py /scans --apply         do it
    backfill.py /scans --no-strip      rename only, leave pages alone
    backfill.py /scans --jobs 4        run 4 files at a time

Files are renamed in place -- nothing moves between folders. Renames land in
the same renames.jsonl the watcher uses, so undo.py reverses them too.
"""

import argparse
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import blankpages
import claude_cli
import rename_scans as R

# Serialises the "pick a free name, then rename into it" step so two workers
# in the same folder cannot both claim the same filename.
_rename_lock = threading.Lock()
_print_lock = threading.Lock()


def say(*parts):
    with _print_lock:
        print(*parts, flush=True)


def process(src: Path, apply: bool, do_strip: bool) -> dict:
    out = {"file": str(src), "stripped": None, "renamed": None, "error": None}

    if do_strip and src.suffix.lower() == ".pdf":
        try:
            res = blankpages.strip(src, apply=apply)
            if res["blank_pages"]:
                out["stripped"] = f"{res['pages']} -> {res['kept']} pages"
                if apply and res["changed"]:
                    blankpages.log_strip(R.STATE_DIR, res)
                elif apply and not res["changed"]:
                    out["stripped"] += f" (NOT applied: {res.get('reason')})"
        except claude_cli.AuthFailure:
            raise  # credentials, not this file -- abort the whole run
        except Exception as e:
            out["error"] = f"strip failed: {e!r}"

    meta, err = R.ask_claude(src)
    if err:
        out["error"] = (out["error"] or "") + f" read failed: {err}"
        return out
    if not meta.get("confident", False):
        out["error"] = (out["error"] or "") + " not confident, left named as-is"
        return out

    with _rename_lock:
        dest = R.unique(src.parent / R.build_name(meta, src))
        if apply:
            try:
                src.rename(dest)
            except OSError as e:
                out["error"] = f"rename failed: {e}"
                return out
    out["renamed"] = dest.name
    if apply:
        R.log_line(R.LOG_FILE, {"old": src.name, "new": dest.name,
                                "dir": str(src.parent), "backfill": True,
                                "meta": meta})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+", type=Path)
    ap.add_argument("--apply", action="store_true", help="make changes")
    ap.add_argument("--no-strip", action="store_true", help="rename only")
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--exclude", action="append", default=[],
                    help="skip any path containing this substring")
    args = ap.parse_args()

    # Match the sync client's umask so rewritten PDFs stay group-writable (664).
    os.umask(0o002)

    # A backfill can run for hours across thousands of files. Finding out at the
    # end that the credentials were dead the whole time is the expensive way.
    say(claude_cli.describe_auth())
    try:
        claude_cli.preflight()
    except claude_cli.AuthFailure as e:
        say(f"AUTHENTICATION FAILURE: {e}")
        return 3

    todo = []
    for root in args.roots:
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p.name.startswith("."):
                continue
            if not R.is_scanner_named(p):
                continue
            if any(x in str(p) for x in args.exclude):
                continue
            todo.append(p)

    mode = "APPLYING" if args.apply else "PREVIEW (no changes)"
    say(f"{len(todo)} scanner-named file(s) found -- {mode}, {args.jobs} at a time\n")
    if not todo:
        return 0

    done = 0
    results = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futs = {pool.submit(process, p, args.apply, not args.no_strip): p
                for p in todo}
        # Iterate in submission order so the output reads in folder order,
        # even though the work itself runs concurrently.
        for fut, p in futs.items():
            try:
                res = fut.result()
            except claude_cli.AuthFailure as e:
                for other in futs:
                    other.cancel()
                say(f"\nAUTHENTICATION FAILURE after {done} file(s): {e}")
                say(claude_cli.describe_auth())
                say("Stopped. Nothing further was read or renamed.")
                return 3
            results.append(res)
            done += 1
            rel = p.parent.name or "."
            line = f"[{done}/{len(todo)}] {rel}/{p.name}"
            if res["stripped"]:
                line += f"\n      strip: {res['stripped']}"
            if res["renamed"]:
                line += f"\n      name:  {res['renamed']}"
            if res["error"]:
                line += f"\n      ERROR: {res['error'].strip()}"
            say(line)

    ok = sum(1 for r in results if r["renamed"] and not r["error"])
    stripped = sum(1 for r in results if r["stripped"])
    errs = [r for r in results if r["error"]]
    say(f"\n--- {ok}/{len(todo)} named, {stripped} had blank pages, "
        f"{len(errs)} problem(s)")
    for r in errs:
        say(f"    {Path(r['file']).name}: {r['error'].strip()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
