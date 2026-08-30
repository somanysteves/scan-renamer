"""One pass over the folder, and the conditions under which it stops the world."""

import pytest

import blankpages
import claude_cli
import rename_scans as R

GOOD = {"kind": "document", "date": "2026-03-14", "subject": "Pat",
        "detail": "Northwind Testing Invoice TEST-00042", "confident": True}


@pytest.fixture(autouse=True)
def no_stripping(monkeypatch):
    """Blank-page removal has its own tests; keep it out of these."""
    monkeypatch.setattr(R, "STRIP_BLANKS", False)


def answers(monkeypatch, *results):
    """Queue up replies for successive ask_claude calls; the last one repeats."""
    queue = list(results)

    def fake(path):
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(R, "ask_claude", fake)


# --- the happy path --------------------------------------------------------

def test_a_settled_scan_is_renamed_and_logged(sandbox, args, monkeypatch):
    src = sandbox.scan()
    answers(monkeypatch, (GOOD, None))

    R.reconcile(args())

    assert not src.exists()
    assert (sandbox.scans / "2026-03-14 Pat Northwind Testing Invoice "
                            "TEST-00042.pdf").exists()
    logged = sandbox.renames()
    assert len(logged) == 1
    assert logged[0]["old"] == "Epson_08302026161500.pdf"


def test_files_you_named_yourself_are_never_touched(sandbox, args, monkeypatch):
    keep = sandbox.scans / "2026-03-14 Pat Northwind Invoice.pdf"
    keep.write_bytes(b"%PDF-1.4\n")
    answers(monkeypatch, (GOOD, None))

    R.reconcile(args())

    assert keep.exists()
    assert sandbox.renames() == []


def test_an_unsettled_scan_is_left_for_the_next_pass(sandbox, args, monkeypatch):
    """The sync client may still be writing it."""
    sandbox.scan()
    answers(monkeypatch, (GOOD, None))

    R.reconcile(args(now=False))  # honour SETTLE_SECONDS

    assert sandbox.renames() == []


def test_dry_run_changes_nothing_on_disk_or_in_the_log(sandbox, args, monkeypatch):
    src = sandbox.scan()
    answers(monkeypatch, (GOOD, None))

    R.reconcile(args(dry_run=True))

    assert src.exists()
    assert sandbox.renames() == []
    assert sandbox.skips() == []


def test_a_name_collision_does_not_overwrite_the_existing_file(sandbox, args,
                                                               monkeypatch):
    existing = sandbox.scans / ("2026-03-14 Pat Northwind Testing Invoice "
                               "TEST-00042.pdf")
    existing.write_bytes(b"original")
    sandbox.scan()
    answers(monkeypatch, (GOOD, None))

    R.reconcile(args())

    assert existing.read_bytes() == b"original"
    assert sandbox.renames()[0]["new"].endswith("-2.pdf")


# --- per-file outcomes -----------------------------------------------------

def test_an_unconfident_reply_leaves_the_file_alone_permanently(sandbox, args,
                                                                monkeypatch):
    src = sandbox.scan()
    answers(monkeypatch, ({"confident": False}, None))

    R.reconcile(args())

    assert src.exists()
    skips = sandbox.skips()
    assert skips[0]["terminal"] is True
    assert "Epson_08302026161500.pdf" in R.give_up_on()


def test_a_per_file_error_is_recorded_as_retryable(sandbox, args, monkeypatch):
    src = sandbox.scan()
    answers(monkeypatch, (None, "timeout"))

    R.reconcile(args())

    assert src.exists()
    assert sandbox.skips()[0]["reason"] == "timeout"
    assert "Epson_08302026161500.pdf" not in R.give_up_on()


# --- stopping the world ----------------------------------------------------

def test_a_credential_failure_aborts_the_pass_immediately(sandbox, args,
                                                          monkeypatch):
    """It must not become one skip per file. That is what silently blacklisted
    nine scans over eleven days."""
    for n in range(4):
        sandbox.scan(f"Epson_0830202616150{n}.pdf")
    answers(monkeypatch, claude_cli.AuthFailure("OAuth session expired"))

    with pytest.raises(claude_cli.AuthFailure):
        R.reconcile(args())

    assert sandbox.skips() == []
    assert sandbox.renames() == []


def test_a_credential_failure_during_blank_stripping_also_aborts(sandbox, args,
                                                                 monkeypatch):
    """The strip step is wrapped in a catch-all so a bad PDF cannot block a
    rename. That wrapper must not swallow a credential failure -- doing so is
    precisely why the folder kept churning while nothing was being named."""
    monkeypatch.setattr(R, "STRIP_BLANKS", True)
    sandbox.scan()

    def boom(*a, **k):
        raise claude_cli.AuthFailure("OAuth session expired")
    monkeypatch.setattr(blankpages, "strip", boom)
    answers(monkeypatch, (GOOD, None))

    with pytest.raises(claude_cli.AuthFailure):
        R.reconcile(args())


def test_an_ordinary_strip_failure_still_does_not_block_the_rename(sandbox, args,
                                                                   monkeypatch):
    monkeypatch.setattr(R, "STRIP_BLANKS", True)
    sandbox.scan()

    def boom(*a, **k):
        raise ValueError("corrupt pdf")
    monkeypatch.setattr(blankpages, "strip", boom)
    answers(monkeypatch, (GOOD, None))

    R.reconcile(args())

    assert len(sandbox.renames()) == 1


def test_enough_failures_in_a_row_is_treated_as_systemic(sandbox, args,
                                                         monkeypatch):
    """A key revoked while running makes the CLI hang rather than fail fast, so
    it shows up only as every call failing in turn."""
    for n in range(R.MAX_CONSECUTIVE_FAILURES + 2):
        sandbox.scan(f"Epson_083020261615{n:02d}.pdf")
    answers(monkeypatch, (None, "timeout"))

    with pytest.raises(R.SystemicFailure):
        R.reconcile(args(), streak=[0])


def test_the_streak_is_carried_between_passes_rather_than_reset(sandbox, args,
                                                                monkeypatch):
    """Failures spread across poll intervals must still add up; otherwise a
    folder that receives one scan at a time never trips the breaker at all."""
    streak = [0]
    answers(monkeypatch, (None, "timeout"))
    sandbox.scan("Epson_08302026161500.pdf")

    R.reconcile(args(), streak=streak)
    assert streak[0] == 1

    R.reconcile(args(), streak=streak)
    assert streak[0] == 2  # not back to 1


def test_one_success_clears_the_streak(sandbox, args, monkeypatch):
    """Occasional timeouts on big documents are normal and must not accumulate
    into a false alarm."""
    streak = [R.MAX_CONSECUTIVE_FAILURES - 1]
    sandbox.scan()
    answers(monkeypatch, (GOOD, None))

    R.reconcile(args(), streak=streak)

    assert streak[0] == 0


def test_an_unconfident_reply_is_not_a_failure(sandbox, args, monkeypatch):
    """The call worked; the model simply could not identify the scan."""
    streak = [R.MAX_CONSECUTIVE_FAILURES - 1]
    sandbox.scan()
    answers(monkeypatch, ({"confident": False}, None))

    R.reconcile(args(), streak=streak)

    assert streak[0] == 0
