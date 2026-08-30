"""What the watcher refuses to look at twice, and why."""

import rename_scans as R


def skip(sandbox, name, **extra):
    R.log_line(R.SKIP_FILE, dict(old=name, reason="boom", **extra))


def test_nothing_is_given_up_on_to_begin_with(sandbox):
    assert R.give_up_on() == set()


def test_a_renamed_file_is_done(sandbox):
    R.log_line(R.LOG_FILE, {"old": "Epson_1.pdf", "new": "2026-03-14 X.pdf"})
    assert "Epson_1.pdf" in R.give_up_on()


def test_one_transient_failure_is_retried(sandbox):
    """A timeout or a bad reply should not blacklist a scan forever."""
    skip(sandbox, "Epson_1.pdf")
    assert "Epson_1.pdf" not in R.give_up_on()


def test_a_file_is_abandoned_after_max_attempts(sandbox):
    for _ in range(R.MAX_ATTEMPTS):
        skip(sandbox, "Epson_1.pdf")
    assert "Epson_1.pdf" in R.give_up_on()


def test_a_terminal_skip_is_not_retried_at_all(sandbox):
    """The model read it fine and still could not identify it; retrying only
    costs tokens."""
    skip(sandbox, "Epson_1.pdf", terminal=True)
    assert "Epson_1.pdf" in R.give_up_on()


def test_auth_era_skips_never_count_against_a_file(sandbox):
    """The regression that stranded nine real scans.

    Eleven days of credential failure logged three skips per file and
    permanently blacklisted every one of them, even though not a single scan
    had actually been read.
    """
    for _ in range(R.MAX_ATTEMPTS * 2):
        skip(sandbox, "Epson_1.pdf", auth=True)
    assert "Epson_1.pdf" not in R.give_up_on()


def test_auth_skips_do_not_mask_genuine_attempts(sandbox):
    """Mixed history: only the real attempts are counted."""
    for _ in range(5):
        skip(sandbox, "Epson_1.pdf", auth=True)
    for _ in range(R.MAX_ATTEMPTS):
        skip(sandbox, "Epson_1.pdf")
    assert "Epson_1.pdf" in R.give_up_on()


def test_a_truncated_log_line_does_not_break_the_read(sandbox):
    """Logs are appended to by a process that can be killed mid-write."""
    R.log_line(R.LOG_FILE, {"old": "Epson_1.pdf", "new": "a.pdf"})
    with R.LOG_FILE.open("a") as fh:
        fh.write('{"old": "Epson_2.pdf", "ne')
    assert R.give_up_on() == {"Epson_1.pdf"}


def test_records_without_a_filename_are_ignored(sandbox):
    R.log_line(R.SKIP_FILE, {"reason": "no file here"})
    assert R.give_up_on() == set()


def test_every_record_is_timestamped(sandbox):
    R.log_line(R.LOG_FILE, {"old": "a.pdf", "new": "b.pdf"})
    assert "ts" in next(iter(R.read_jsonl(R.LOG_FILE)))
