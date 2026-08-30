#!/usr/bin/env python3
"""Find and remove blank pages left behind by duplex scanning.

Two-stage detection, because pixel statistics alone are not safe here.

Measured against the real scans in this folder:
    blank pages (fold lines, speckle, dust)   0.0008% - 0.2465% ink
    sparsest real content (a signature block)          0.6335% ink
    ordinary content pages                          5%   - 61%   ink

Those two classes are only 2.6x apart, so any single threshold either keeps
blank pages or deletes signature pages. Instead:

    ink < INK_BLANK      -> blank, no question
    ink > INK_CONTENT    -> content, no question
    in between           -> render the page and let Claude look at it

Only a handful of pages per document ever land in the middle band, so the
adjudication is cheap. Everything fails safe: any error, timeout, or unparsable
answer keeps the page.

The one thing that does NOT fail safe is a credential failure, and that is
deliberate. Failing safe there means every ambiguous page is silently kept
while the caller carries on rewriting files -- the folder churns, the logs look
busy, and nothing tells you the model has not been reachable for a week.
claude_cli.AuthFailure is allowed to propagate and stop the caller instead.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import claude_cli

RENDER_DPI = 40          # for ink measurement; small is fine
ADJUDICATE_DPI = 100     # for Claude to actually look at
CROP_FRAC = 0.04         # ignore this fraction of each edge (scanner borders)
DARK_MARGIN = 40         # a pixel is ink if this much darker than the paper

# Bounds of the "ask Claude" band. Deliberately wide: the sparsest real content
# seen was 0.63% and the darkest blank 0.25%, so both fall inside it.
INK_BLANK = 0.0010       # 0.10% - below this, certainly blank
INK_CONTENT = 0.0100     # 1.00% - above this, certainly content

ADJUDICATE_PROMPT = """Look at the image {name}. It is one page of a scanned
paper document, and I need to know whether it is a blank page produced by a
double-sided scanner.

Reply with ONLY a JSON object:

{{"blank": true or false, "note": "a few words on what you see"}}

"blank" is true only if the page carries NO meaningful content whatsoever.

These do NOT count as content -- a page with only these is blank:
  fold and crease lines, speckle, dust, scanner edge bands or black borders,
  faint grey bleed-through from printing on the reverse side, punch holes.

These DO count as content -- the page is NOT blank if it has any of them:
  any printed or handwritten text however small, a signature, initials, a
  stamp, a logo, a letterhead, a form field, a table, a photograph, a barcode,
  a page number.

If you are unsure, answer false. Keeping a page costs nothing; deleting a page
with a signature on it loses information permanently.
"""


def page_count(pdf: Path) -> int:
    out = subprocess.run(["pdfinfo", str(pdf)], capture_output=True,
                         text=True).stdout
    m = re.search(r"^Pages:\s+(\d+)", out, re.M)
    return int(m.group(1)) if m else 0


def read_pgm(path: Path):
    """Parse a binary PGM (P5) -- avoids needing Pillow or numpy in the image."""
    data = path.read_bytes()
    fields, pos = [], 2  # skip magic "P5"
    while len(fields) < 3:
        while pos < len(data) and data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b"#":
            while data[pos:pos + 1] not in (b"\n", b""):
                pos += 1
            continue
        start = pos
        while pos < len(data) and not data[pos:pos + 1].isspace():
            pos += 1
        fields.append(int(data[start:pos]))
    return fields[0], fields[1], data[pos + 1:]


def ink_fraction(pdf: Path, page: int) -> float:
    """Fraction of cropped pixels that are ink. -1.0 if the page won't render."""
    with tempfile.TemporaryDirectory() as td:
        prefix = Path(td) / "p"
        subprocess.run(
            ["pdftoppm", "-gray", "-r", str(RENDER_DPI), "-f", str(page),
             "-l", str(page), "-singlefile", str(pdf), str(prefix)],
            capture_output=True, check=False,
        )
        pgm = prefix.with_suffix(".pgm")
        if not pgm.exists():
            return -1.0
        w, h, px = read_pgm(pgm)
        if w == 0 or h == 0:
            return -1.0

        x0, x1 = int(w * CROP_FRAC), int(w * (1 - CROP_FRAC))
        y0, y1 = int(h * CROP_FRAC), int(h * (1 - CROP_FRAC))
        vals = []
        for y in range(y0, y1):
            vals.extend(px[y * w + x0: y * w + x1])
        if not vals:
            return -1.0

        # Paper level from the 90th percentile, so a dark band or two does not
        # drag the reference brightness down and hide real ink.
        paper = sorted(vals)[int(len(vals) * 0.90)]
        cutoff = paper - DARK_MARGIN
        return sum(1 for v in vals if v < cutoff) / len(vals)


def adjudicate(pdf: Path, page: int):
    """Render one page and ask Claude whether it is truly blank.

    Returns (is_blank, note). Fails safe to (False, reason) so an unreachable
    or confused model never causes a page to be deleted -- except for a
    credential failure, which propagates as claude_cli.AuthFailure because
    quietly keeping every page would hide the outage rather than report it.
    """
    with tempfile.TemporaryDirectory() as td:
        prefix = Path(td) / f"page{page}"
        subprocess.run(
            ["pdftoppm", "-png", "-r", str(ADJUDICATE_DPI), "-f", str(page),
             "-l", str(page), "-singlefile", str(pdf), str(prefix)],
            capture_output=True, check=False,
        )
        png = prefix.with_suffix(".png")
        if not png.exists():
            return False, "render failed"
        data, err = claude_cli.ask_json(
            ADJUDICATE_PROMPT.format(name=png.name), cwd=td)
        if err:
            return False, f"kept ({err})"
        return bool(data.get("blank")), str(data.get("note", ""))[:60]


def plan(pdf: Path):
    """Classify every page. Returns (total, [(page, ink, verdict, note)])."""
    total = page_count(pdf)
    rows = []
    for i in range(1, total + 1):
        ink = ink_fraction(pdf, i)
        if ink < 0:
            rows.append((i, ink, "content", "unreadable, kept"))
        elif ink < INK_BLANK:
            rows.append((i, ink, "blank", "clearly blank"))
        elif ink > INK_CONTENT:
            rows.append((i, ink, "content", ""))
        else:
            is_blank, note = adjudicate(pdf, i)
            rows.append((i, ink, "blank" if is_blank else "content",
                         f"asked Claude: {note}"))
    return total, rows


def strip(pdf: Path, apply: bool = False):
    """Remove blank pages from `pdf`, rewriting it in place.

    Returns a result dict. Makes no change unless there is at least one blank
    page and at least one page left over.
    """
    total, rows = plan(pdf)
    blanks = [i for i, _, v, _ in rows if v == "blank"]
    keep = [i for i, _, v, _ in rows if v == "content"]
    result = {"file": pdf.name, "pages": total, "blank_pages": blanks,
              "kept": len(keep), "rows": rows, "changed": False}

    if not blanks:
        result["reason"] = "no blank pages"
        return result
    if not keep:
        # Every page looked blank. Far more likely a detection failure than a
        # document with nothing in it, so leave the file completely alone.
        result["reason"] = "every page looked blank - left untouched"
        return result
    if not apply:
        result["reason"] = "preview only"
        return result

    tmp = pdf.with_name(pdf.name + ".stripped.tmp")
    try:
        proc = subprocess.run(
            ["qpdf", str(pdf), "--pages", ".", ",".join(map(str, keep)),
             "--", str(tmp)],
            capture_output=True, text=True,
        )
        # qpdf exits 3 on recoverable warnings but still writes valid output.
        if proc.returncode not in (0, 3) or not tmp.exists():
            result["reason"] = f"qpdf failed: {proc.stderr.strip()[:150]}"
            tmp.unlink(missing_ok=True)
            return result

        st = pdf.stat()
        # Replace in place so the sync client uploads this as a new revision of
        # the same remote file, keeping the pre-strip version recoverable.
        os.replace(tmp, pdf)
        os.utime(pdf, (st.st_atime, st.st_mtime))  # keep the scan time
        result["changed"] = True
        result["reason"] = f"removed {len(blanks)} of {total} pages"
    except OSError as e:
        tmp.unlink(missing_ok=True)
        result["reason"] = f"error: {e}"
    return result


def log_strip(state_dir: Path, result: dict) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / "strips.jsonl").open("a") as fh:
        fh.write(json.dumps({
            "file": result["file"], "pages": result["pages"],
            "removed": result["blank_pages"], "kept": result["kept"],
            "reason": result.get("reason", ""),
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        }) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pdfs", nargs="+", type=Path)
    ap.add_argument("--apply", action="store_true",
                    help="actually rewrite the files (default is a preview)")
    args = ap.parse_args()

    for pdf in args.pdfs:
        if not pdf.is_file():
            print(f"{pdf}: not found")
            continue
        try:
            result = strip(pdf, apply=args.apply)
        except claude_cli.AuthFailure as e:
            print(f"\nAUTHENTICATION FAILURE: {e}", file=sys.stderr)
            print(f"{claude_cli.describe_auth()}", file=sys.stderr)
            return 3
        blanks = result["blank_pages"]
        print(f"\n{pdf.name}  ({result['pages']} pages, "
              f"{len(blanks)} blank)  -- {result.get('reason','')}")
        for i, ink, verdict, note in result["rows"]:
            tag = "BLANK" if verdict == "blank" else "     "
            ink_s = "  n/a  " if ink < 0 else f"{ink*100:7.4f}%"
            print(f"   p{i:<3} ink={ink_s}  {tag}  {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
