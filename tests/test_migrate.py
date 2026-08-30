"""Subject-first to date-first, by string surgery only."""

import pytest

import migrate_existing as M


def plan_names(tmp_path, *names):
    for n in names:
        (tmp_path / n).write_bytes(b"x")
    moves, leave = M.plan(tmp_path, recurse=False)
    return ({src.name: dst.name for src, dst in moves},
            sorted(p.name for p in leave))


def test_subject_first_becomes_date_first(tmp_path):
    moves, _ = plan_names(tmp_path, "Rusty 2025-04-15 Acacia Vet Invoice 195752.pdf")
    assert moves == {"Rusty 2025-04-15 Acacia Vet Invoice 195752.pdf":
                     "2025-04-15 Rusty Acacia Vet Invoice 195752.pdf"}


def test_a_two_word_subject_is_kept_together(tmp_path):
    moves, _ = plan_names(tmp_path, "John Smith 2025-04-15 IRS Notice.pdf")
    assert moves == {"John Smith 2025-04-15 IRS Notice.pdf":
                     "2025-04-15 John Smith IRS Notice.pdf"}


def test_month_only_dates_are_handled(tmp_path):
    moves, _ = plan_names(tmp_path, "Rusty 2025-04 Acacia Vet Invoice.pdf")
    assert moves == {"Rusty 2025-04 Acacia Vet Invoice.pdf":
                     "2025-04 Rusty Acacia Vet Invoice.pdf"}


def test_files_already_date_first_are_untouched(tmp_path):
    moves, leave = plan_names(tmp_path, "2025-04-15 Rusty Acacia Vet Invoice.pdf")
    assert moves == {} and leave == []


def test_photos_are_skipped(tmp_path):
    moves, leave = plan_names(tmp_path, "Photo - Wedding Photobooth.jpg")
    assert moves == {} and leave == []


@pytest.mark.parametrize("name", [
    "receipt from the vet.pdf",
    "Epson_08302026161500.pdf",
    "notes.txt",
])
def test_anything_it_cannot_parse_is_reported_not_guessed_at(tmp_path, name):
    """Confidently renaming a file it misread would be worse than leaving it."""
    moves, leave = plan_names(tmp_path, name)
    assert moves == {}
    assert leave == [name]


def test_hidden_files_are_ignored(tmp_path):
    moves, leave = plan_names(tmp_path, ".DS_Store")
    assert moves == {} and leave == []


def test_apply_writes_an_undoable_record(tmp_path, monkeypatch, capsys):
    import json
    state = tmp_path / "state"
    monkeypatch.setattr(M, "SCAN_DIR", tmp_path)
    monkeypatch.setattr(M, "STATE_DIR", state)
    monkeypatch.setattr(M, "LOG_FILE", state / "renames.jsonl")
    (tmp_path / "Rusty 2025-04-15 Acacia Vet Invoice.pdf").write_bytes(b"x")
    monkeypatch.setattr("sys.argv", ["migrate_existing.py", "--apply"])

    M.main()

    rec = json.loads((state / "renames.jsonl").read_text())
    assert rec["new"] == "2025-04-15 Rusty Acacia Vet Invoice.pdf"
    assert rec["migration"] is True
    assert (tmp_path / rec["new"]).exists()


def test_preview_is_the_default(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "SCAN_DIR", tmp_path)
    src = tmp_path / "Rusty 2025-04-15 Acacia Vet Invoice.pdf"
    src.write_bytes(b"x")
    monkeypatch.setattr("sys.argv", ["migrate_existing.py"])

    M.main()

    assert src.exists()


def test_an_existing_target_is_never_overwritten(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    monkeypatch.setattr(M, "SCAN_DIR", tmp_path)
    monkeypatch.setattr(M, "STATE_DIR", state)
    monkeypatch.setattr(M, "LOG_FILE", state / "renames.jsonl")
    (tmp_path / "Rusty 2025-04-15 Acacia Vet Invoice.pdf").write_bytes(b"source")
    (tmp_path / "2025-04-15 Rusty Acacia Vet Invoice.pdf").write_bytes(b"target")
    monkeypatch.setattr("sys.argv", ["migrate_existing.py", "--apply"])

    M.main()

    assert (tmp_path / "2025-04-15 Rusty Acacia Vet Invoice.pdf"
            ).read_bytes() == b"target"
    assert "SKIP (target exists)" in capsys.readouterr().out
