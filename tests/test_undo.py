"""Reversing renames, including the ones written under older conventions."""

import json
from datetime import UTC, datetime, timedelta

import pytest

import undo


@pytest.fixture
def logs(tmp_path, monkeypatch):
    scans = tmp_path / "scans"
    scans.mkdir()
    log = tmp_path / "renames.jsonl"
    monkeypatch.setattr(undo, "SCAN_DIR", scans)
    monkeypatch.setattr(undo, "LOG_FILES", [log])

    def write(*records):
        with log.open("a") as fh:
            for r in records:
                r.setdefault("ts", datetime.now(UTC).isoformat(
                    timespec="seconds"))
                fh.write(json.dumps(r) + "\n")

    write.dir = scans
    return write


# --- parse_since -----------------------------------------------------------

@pytest.mark.parametrize("text,delta", [
    ("30m", timedelta(minutes=30)), ("2h", timedelta(hours=2)),
    ("1d", timedelta(days=1)), ("3H", timedelta(hours=3)),
])
def test_parse_since_understands_the_documented_units(text, delta):
    got = undo.parse_since(text)
    expected = datetime.now(UTC) - delta
    assert abs((got - expected).total_seconds()) < 5


@pytest.mark.parametrize("bad", ["yesterday", "2w", "", "h", "2 h"])
def test_parse_since_refuses_anything_else(bad):
    """Guessing at a duration could reverse far more than intended."""
    with pytest.raises(SystemExit):
        undo.parse_since(bad)


# --- resolve_dir: three logging conventions in one file --------------------

def test_a_record_with_no_directory_is_the_scans_root(monkeypatch, tmp_path):
    monkeypatch.setattr(undo, "SCAN_DIR", tmp_path)
    assert undo.resolve_dir({}) == tmp_path


def test_a_container_path_maps_onto_the_host(monkeypatch, tmp_path):
    monkeypatch.setattr(undo, "SCAN_DIR", tmp_path)
    assert undo.resolve_dir({"dir": "/scans/Invoices"}) == tmp_path / "Invoices"


def test_the_bare_container_root_maps_onto_the_host_root(monkeypatch, tmp_path):
    monkeypatch.setattr(undo, "SCAN_DIR", tmp_path)
    assert undo.resolve_dir({"dir": "/scans"}) == tmp_path


def test_a_relative_path_is_taken_from_the_scans_root(monkeypatch, tmp_path):
    monkeypatch.setattr(undo, "SCAN_DIR", tmp_path)
    assert undo.resolve_dir({"dir": "Invoices"}) == tmp_path / "Invoices"


# --- reversing -------------------------------------------------------------

def run(argv, monkeypatch):
    monkeypatch.setattr("sys.argv", ["undo.py", *argv])
    return undo.main()


def test_a_rename_is_reversed(logs, monkeypatch):
    (logs.dir / "2026-03-14 Pat Invoice.pdf").write_bytes(b"x")
    logs({"old": "Epson_1.pdf", "new": "2026-03-14 Pat Invoice.pdf"})

    run(["--all"], monkeypatch)

    assert (logs.dir / "Epson_1.pdf").exists()
    assert not (logs.dir / "2026-03-14 Pat Invoice.pdf").exists()


def test_running_it_twice_is_harmless(logs, monkeypatch):
    (logs.dir / "2026-03-14 Pat Invoice.pdf").write_bytes(b"x")
    logs({"old": "Epson_1.pdf", "new": "2026-03-14 Pat Invoice.pdf"})

    run(["--all"], monkeypatch)
    run(["--all"], monkeypatch)

    assert (logs.dir / "Epson_1.pdf").read_bytes() == b"x"


def test_a_file_you_have_since_moved_is_skipped(logs, monkeypatch, capsys):
    logs({"old": "Epson_1.pdf", "new": "2026-03-14 Pat Invoice.pdf"})
    run(["--all"], monkeypatch)
    assert "skip (gone)" in capsys.readouterr().out


def test_an_occupied_original_name_is_never_overwritten(logs, monkeypatch,
                                                        capsys):
    (logs.dir / "2026-03-14 Pat Invoice.pdf").write_bytes(b"renamed")
    (logs.dir / "Epson_1.pdf").write_bytes(b"something else")
    logs({"old": "Epson_1.pdf", "new": "2026-03-14 Pat Invoice.pdf"})

    run(["--all"], monkeypatch)

    assert (logs.dir / "Epson_1.pdf").read_bytes() == b"something else"
    assert "skip (occupied)" in capsys.readouterr().out


def test_last_n_reverses_only_the_most_recent(logs, monkeypatch):
    for n in (1, 2, 3):
        (logs.dir / f"new{n}.pdf").write_bytes(b"x")
        logs({"old": f"old{n}.pdf", "new": f"new{n}.pdf"})

    run(["--last", "1"], monkeypatch)

    assert (logs.dir / "old3.pdf").exists()
    assert (logs.dir / "new1.pdf").exists()
    assert (logs.dir / "new2.pdf").exists()


def test_since_reverses_only_recent_renames(logs, monkeypatch):
    old_ts = (datetime.now(UTC) - timedelta(days=3)).isoformat(
        timespec="seconds")
    (logs.dir / "new1.pdf").write_bytes(b"x")
    (logs.dir / "new2.pdf").write_bytes(b"x")
    logs({"old": "old1.pdf", "new": "new1.pdf", "ts": old_ts})
    logs({"old": "old2.pdf", "new": "new2.pdf"})

    run(["--since", "1h"], monkeypatch)

    assert (logs.dir / "new1.pdf").exists()
    assert (logs.dir / "old2.pdf").exists()


def test_reversal_is_newest_first(logs, monkeypatch):
    """A file renamed twice must walk back through its intermediate name, not
    jump straight to the oldest and collide."""
    (logs.dir / "final.pdf").write_bytes(b"x")
    logs({"old": "Epson_1.pdf", "new": "middle.pdf"},
         {"old": "middle.pdf", "new": "final.pdf"})

    run(["--all"], monkeypatch)

    assert (logs.dir / "Epson_1.pdf").exists()


def test_listing_changes_nothing(logs, monkeypatch):
    (logs.dir / "new1.pdf").write_bytes(b"x")
    logs({"old": "old1.pdf", "new": "new1.pdf"})

    run([], monkeypatch)

    assert (logs.dir / "new1.pdf").exists()


def test_an_empty_log_is_not_an_error(logs, monkeypatch, capsys):
    assert run(["--all"], monkeypatch) == 0
    assert "no renames logged yet" in capsys.readouterr().out
