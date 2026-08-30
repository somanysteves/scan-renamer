"""Blank-page detection. Every ambiguity resolves toward keeping the page."""

import subprocess

import pytest

import blankpages as B
import claude_cli


def pgm(width, height, dark_pixels=0, comment=False):
    """A minimal binary PGM, as pdftoppm -gray would emit."""
    marker = "# generated\n" if comment else ""
    header = f"P5\n{marker}{width} {height}\n255\n"
    body = bytes([0] * dark_pixels + [255] * (width * height - dark_pixels))
    return header.encode() + body


# --- PGM parsing (no Pillow or numpy in the image) -------------------------

def test_read_pgm_parses_dimensions_and_pixels(tmp_path):
    p = tmp_path / "a.pgm"
    p.write_bytes(pgm(4, 3))
    w, h, px = B.read_pgm(p)
    assert (w, h) == (4, 3)
    assert len(px) == 12


def test_read_pgm_skips_comments(tmp_path):
    p = tmp_path / "a.pgm"
    p.write_bytes(pgm(4, 3, comment=True))
    assert B.read_pgm(p)[:2] == (4, 3)


def test_a_page_that_will_not_render_is_treated_as_content(tmp_path,
                                                           monkeypatch):
    """Unreadable is not the same as empty."""
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    assert B.ink_fraction(tmp_path / "missing.pdf", 1) == -1.0


# --- the routing decision --------------------------------------------------

def route(monkeypatch, inks, adjudication=None):
    """Drive plan() with fixed ink readings and a stubbed adjudicator."""
    monkeypatch.setattr(B, "page_count", lambda pdf: len(inks))
    monkeypatch.setattr(B, "ink_fraction", lambda pdf, i: inks[i - 1])
    calls = []

    def fake_adjudicate(pdf, page):
        calls.append(page)
        if isinstance(adjudication, Exception):
            raise adjudication
        return adjudication
    monkeypatch.setattr(B, "adjudicate", fake_adjudicate)
    return calls


def test_clearly_blank_pages_are_not_sent_to_the_model(tmp_path, monkeypatch):
    calls = route(monkeypatch, [0.0001])
    _, rows = B.plan(tmp_path / "a.pdf")
    assert rows[0][2] == "blank"
    assert calls == []


def test_clearly_inked_pages_are_not_sent_to_the_model(tmp_path, monkeypatch):
    calls = route(monkeypatch, [0.25])
    _, rows = B.plan(tmp_path / "a.pdf")
    assert rows[0][2] == "content"
    assert calls == []


@pytest.mark.parametrize("ink", [0.0025, 0.0063, 0.0099])
def test_the_ambiguous_band_is_adjudicated(tmp_path, monkeypatch, ink):
    """A signature block measured 0.63% and the darkest blank 0.25%, so both
    have to land inside the band rather than on one side of a threshold."""
    calls = route(monkeypatch, [ink], adjudication=(False, "signature"))
    _, rows = B.plan(tmp_path / "a.pdf")
    assert calls == [1]
    assert rows[0][2] == "content"


def test_an_unreachable_model_keeps_the_page(tmp_path, monkeypatch):
    route(monkeypatch, [0.005], adjudication=(False, "kept (timeout)"))
    _, rows = B.plan(tmp_path / "a.pdf")
    assert rows[0][2] == "content"


def test_a_credential_failure_is_not_absorbed_as_keep_the_page(tmp_path,
                                                               monkeypatch):
    """Failing safe here would hide the outage: pages get kept, files still get
    rewritten, the folder looks busy, and nothing reports the problem."""
    route(monkeypatch, [0.005],
          adjudication=claude_cli.AuthFailure("OAuth session expired"))
    with pytest.raises(claude_cli.AuthFailure):
        B.plan(tmp_path / "a.pdf")


# --- rewriting -------------------------------------------------------------

def test_a_file_with_no_blank_pages_is_not_rewritten(tmp_path, monkeypatch):
    """No churn for the sync client to upload."""
    route(monkeypatch, [0.25, 0.30])
    res = B.strip(tmp_path / "a.pdf", apply=True)
    assert res["changed"] is False
    assert res["reason"] == "no blank pages"


def test_a_file_where_every_page_looks_blank_is_left_untouched(tmp_path,
                                                              monkeypatch):
    """Far likelier a detection failure than a document with nothing in it."""
    route(monkeypatch, [0.0001, 0.0001])
    res = B.strip(tmp_path / "a.pdf", apply=True)
    assert res["changed"] is False
    assert "every page looked blank" in res["reason"]


def test_preview_mode_makes_no_change(tmp_path, monkeypatch):
    route(monkeypatch, [0.25, 0.0001])
    res = B.strip(tmp_path / "a.pdf", apply=False)
    assert res["changed"] is False
    assert res["blank_pages"] == [2]
    assert res["reason"] == "preview only"


def test_a_qpdf_failure_leaves_the_original_alone(tmp_path, monkeypatch):
    route(monkeypatch, [0.25, 0.0001])
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4 original\n")

    class Failed:
        returncode = 2
        stderr = "qpdf: unable to write"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Failed())

    res = B.strip(pdf, apply=True)
    assert res["changed"] is False
    assert pdf.read_bytes() == b"%PDF-1.4 original\n"
    assert not (tmp_path / "a.pdf.stripped.tmp").exists()


def test_qpdf_warnings_are_not_treated_as_failure(tmp_path, monkeypatch):
    """qpdf exits 3 on recoverable warnings but still writes valid output, and
    scanner PDFs trigger those warnings routinely."""
    route(monkeypatch, [0.25, 0.0001])
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4 original\n")

    class Warned:
        returncode = 3
        stderr = "operation succeeded with warnings"

    def fake_run(cmd, *a, **k):
        (tmp_path / "a.pdf.stripped.tmp").write_bytes(b"%PDF-1.4 stripped\n")
        return Warned()
    monkeypatch.setattr(subprocess, "run", fake_run)

    res = B.strip(pdf, apply=True)
    assert res["changed"] is True
    assert pdf.read_bytes() == b"%PDF-1.4 stripped\n"


def test_stripping_preserves_the_scan_time(tmp_path, monkeypatch):
    """build_name falls back to the file's mtime, so a rewrite must not reset
    it to the moment the blank page was removed."""
    route(monkeypatch, [0.25, 0.0001])
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4 original\n")
    import os
    os.utime(pdf, (1_000_000, 1_000_000))

    class OK:
        returncode = 0
        stderr = ""

    def fake_run(cmd, *a, **k):
        (tmp_path / "a.pdf.stripped.tmp").write_bytes(b"%PDF-1.4 stripped\n")
        return OK()
    monkeypatch.setattr(subprocess, "run", fake_run)

    B.strip(pdf, apply=True)
    assert pdf.stat().st_mtime == 1_000_000


def test_log_strip_records_what_was_removed(tmp_path):
    import json
    B.log_strip(tmp_path, {"file": "a.pdf", "pages": 10, "blank_pages": [2, 4],
                           "kept": 8, "reason": "removed 2 of 10 pages"})
    rec = json.loads((tmp_path / "strips.jsonl").read_text())
    assert rec["removed"] == [2, 4]
    assert rec["kept"] == 8
    assert rec["ts"]
