"""Filename assembly: the part a human actually sees in the folder."""

import os
import time

import pytest

import rename_scans as R

# --- trim ------------------------------------------------------------------

def test_trim_leaves_short_text_alone():
    assert R.trim("Acacia Vet", 40) == "Acacia Vet"


def test_trim_cuts_on_a_word_boundary():
    """Slicing mid-token turns a trailing '2015' into '20', which reads as a
    wrong date rather than an abbreviated name."""
    assert R.trim("Allianz Form 5498 IRA Contribution 2015", 38) == \
        "Allianz Form 5498 IRA Contribution"


def test_trim_drops_a_separator_left_dangling_by_the_cut():
    assert R.trim("Acacia Vet - Invoice", 14) == "Acacia Vet"


def test_trim_does_not_mangle_text_it_did_not_have_to_cut():
    assert R.trim("Acacia Vet -", 40) == "Acacia Vet -"


# --- clean -----------------------------------------------------------------

@pytest.mark.parametrize("bad", ['a/b', 'a\\b', 'a:b', 'a*b', 'a?b', 'a"b',
                                 'a<b', 'a>b', 'a|b'])
def test_clean_removes_characters_that_break_filenames(bad):
    out = R.clean(bad)
    assert not set(out) & set('/\\:*?"<>|')


def test_clean_removes_control_characters():
    assert "\x07" not in R.clean("Acacia\x07Vet")


def test_clean_collapses_runs_of_dots_and_spaces():
    assert R.clean("Acacia   ...   Vet") == "Acacia Vet"


@pytest.mark.parametrize("junk", [None, 123, "", {}])
def test_clean_tolerates_a_model_returning_the_wrong_type(junk):
    assert R.clean(junk) == ""


# --- scan_date_from_name ---------------------------------------------------

def test_epson_stamp_is_month_day_year():
    assert R.scan_date_from_name("Epson_08302026161500") == "2026-08-30"


def test_numeric_stamp_is_year_month_day():
    assert R.scan_date_from_name("20250412111208_001") == "2025-04-12"


@pytest.mark.parametrize("stem", ["Epson_13322026161500", "Epson_02302026161500"])
def test_impossible_dates_yield_nothing_rather_than_a_wrong_date(stem):
    assert R.scan_date_from_name(stem) is None


def test_a_human_name_encodes_no_scan_date():
    assert R.scan_date_from_name("2026-03-14 Pat Northwind Invoice") is None


# --- is_scanner_named ------------------------------------------------------

@pytest.mark.parametrize("name", [
    "Epson_08302026161500.pdf", "20250412111208_001.jpg",
    "Scan_0002.jpg", "scan 17.png", "IMG_4821.jpeg",
])
def test_scanner_defaults_are_candidates(tmp_path, name):
    assert R.is_scanner_named(tmp_path / name)


@pytest.mark.parametrize("name", [
    "2026-03-14 Pat Northwind Invoice TEST-00042.pdf",
    "Photo - Wedding Photobooth.jpg",
    "Epson_08302026161500.txt",     # right name, wrong kind of file
    "Epson_08302026161500.docx",
    "notes.pdf",
])
def test_everything_else_is_left_alone(tmp_path, name):
    assert not R.is_scanner_named(tmp_path / name)


def test_a_renamed_file_is_never_reconsidered(tmp_path):
    """The rename itself is what makes the work idempotent."""
    meta = {"kind": "document", "date": "2026-03-14", "subject": "Pat",
            "detail": "Northwind Testing Invoice TEST-00042", "confident": True}
    src = tmp_path / "Epson_08302026161500.pdf"
    src.write_bytes(b"%PDF-1.4\n")
    assert R.is_scanner_named(src)
    assert not R.is_scanner_named(tmp_path / R.build_name(meta, src))


# --- build_name ------------------------------------------------------------

def doc(**over):
    meta = {"kind": "document", "date": "2026-03-14", "subject": "Pat",
            "detail": "Northwind Testing Invoice TEST-00042",
            "qualifier": None, "confident": True}
    meta.update(over)
    return meta


@pytest.fixture
def src(tmp_path):
    p = tmp_path / "Epson_08302026161500.pdf"
    p.write_bytes(b"%PDF-1.4\n")
    return p


def test_full_document_is_date_subject_detail(src):
    assert R.build_name(doc(), src) == \
        "2026-03-14 Pat Northwind Testing Invoice TEST-00042.pdf"


def test_qualifier_goes_in_parentheses_at_the_end(src):
    assert R.build_name(doc(qualifier="client copy"), src).endswith(
        "(client copy).pdf")


def test_a_document_with_no_subject_omits_the_slot_entirely(src):
    assert R.build_name(doc(subject=None), src) == \
        "2026-03-14 Northwind Testing Invoice TEST-00042.pdf"


def test_missing_detail_falls_back_rather_than_producing_a_bare_date(src):
    assert R.build_name(doc(detail=None), src) == "2026-03-14 Pat Scanned Document.pdf"


def test_undated_document_falls_back_to_the_scan_date_at_month_precision(src):
    """The scan date only approximates the document's date, and YYYY-MM says so
    instead of inventing a specific day."""
    assert R.build_name(doc(date=None), src).startswith("2026-08 Pat")


def test_undated_document_with_no_stamp_in_the_name_uses_the_mtime(tmp_path):
    p = tmp_path / "Scan_0002.pdf"
    p.write_bytes(b"%PDF-1.4\n")
    os.utime(p, (time.time(), time.mktime((2024, 6, 8, 12, 0, 0, 0, 0, -1))))
    assert R.build_name(doc(date=None), p).startswith("2024-06 ")


@pytest.mark.parametrize("bogus", ["last Tuesday", "2026", "14/03/2026",
                                   "2026-3-4", None, 20260314])
def test_a_date_that_is_not_a_date_is_discarded(src, bogus):
    """A malformed date must never be pasted into the filename verbatim."""
    name = R.build_name(doc(date=bogus), src)
    assert name.startswith("2026-08 ")  # fell back to the scan date


def test_month_only_dates_are_accepted(src):
    assert R.build_name(doc(date="2026-05"), src).startswith("2026-05 Pat")


def test_photos_get_their_own_shape_and_need_no_date(src):
    name = R.build_name({"kind": "photo", "date": None, "subject": None,
                         "detail": "Wedding Photobooth", "confident": True}, src)
    assert name == "Photo - Wedding Photobooth.pdf"


def test_the_name_stays_under_the_length_ceiling(src):
    name = R.build_name(doc(detail="Northwind " * 40, subject="Pat " * 20), src)
    assert len(name) <= R.MAX_NAME_LEN + len(src.suffix)


def test_the_extension_is_preserved_and_lowercased(tmp_path):
    p = tmp_path / "Epson_08302026161500.JPG"
    p.write_bytes(b"x")
    assert R.build_name(doc(), p).endswith(".jpg")


# --- unique ----------------------------------------------------------------

def test_unique_returns_the_name_when_it_is_free(tmp_path):
    assert R.unique(tmp_path / "a.pdf").name == "a.pdf"


def test_unique_suffixes_rather_than_overwriting_an_existing_file(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"x")
    assert R.unique(tmp_path / "a.pdf").name == "a -2.pdf"


def test_unique_keeps_counting_past_the_first_collision(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"x")
    (tmp_path / "a -2.pdf").write_bytes(b"x")
    assert R.unique(tmp_path / "a.pdf").name == "a -3.pdf"
