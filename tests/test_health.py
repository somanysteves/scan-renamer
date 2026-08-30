"""The halt marker and the healthcheck: how an outage becomes visible."""

import json
import os
import time

import claude_cli
import rename_scans as R


def test_healthcheck_is_unhealthy_before_the_first_pass(sandbox):
    assert R.healthcheck() == 1


def test_healthcheck_is_healthy_after_a_pass(sandbox):
    R.HEARTBEAT_FILE.touch()
    assert R.healthcheck() == 0


def test_healthcheck_goes_unhealthy_when_passes_stop(sandbox):
    """A watcher that is still running but no longer looping is not healthy."""
    R.HEARTBEAT_FILE.touch()
    stale = time.time() - (R.POLL_SECONDS * 3 + R.CLAUDE_TIMEOUT + 60)
    os.utime(R.HEARTBEAT_FILE, (stale, stale))
    assert R.healthcheck() == 1


def test_one_missed_poll_is_not_yet_unhealthy(sandbox):
    """Naming a large document legitimately takes a while."""
    R.HEARTBEAT_FILE.touch()
    recent = time.time() - (R.POLL_SECONDS + 5)
    os.utime(R.HEARTBEAT_FILE, (recent, recent))
    assert R.healthcheck() == 0


def test_a_halt_marker_makes_the_container_unhealthy(sandbox):
    R.HEARTBEAT_FILE.touch()
    R.halt("AUTHENTICATION FAILURE", "OAuth session expired", "oauth")
    assert R.healthcheck() == 1


def test_a_corrupt_halt_marker_still_reads_as_unhealthy(sandbox):
    """Fail toward reporting a problem, never toward hiding one."""
    R.HEARTBEAT_FILE.touch()
    R.HALT_FILE.write_text("{ this is not json")
    assert R.healthcheck() == 1


def test_halt_records_what_happened(sandbox):
    R.halt("AUTHENTICATION FAILURE", "OAuth session expired", "oauth")
    rec = json.loads(R.HALT_FILE.read_text())
    assert rec["title"] == "AUTHENTICATION FAILURE"
    assert rec["error"] == "OAuth session expired"
    assert rec["mode"] == "oauth"
    assert rec["ts"]


def test_halt_shouts_to_stderr(sandbox, capsys):
    """The log line has to be impossible to mistake for a naming miss."""
    R.halt("AUTHENTICATION FAILURE", "OAuth session expired", "oauth")
    err = capsys.readouterr().err
    assert "AUTHENTICATION FAILURE" in err
    assert "NO SCANS WILL BE PROCESSED" in err
    assert "OAuth session expired" in err


def test_halt_never_prints_the_api_key(sandbox, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-super-secret-value")
    R.halt("AUTHENTICATION FAILURE", "Invalid API key", "api-key")
    out = capsys.readouterr()
    assert "sk-ant" not in out.err + out.out
    assert "sk-ant" not in R.HALT_FILE.read_text()


def test_halt_survives_an_unwritable_state_dir(sandbox, capsys, monkeypatch):
    """Losing the marker must not also lose the banner."""
    monkeypatch.setattr(R, "HALT_FILE", sandbox.state / "nope" / "x.json")
    monkeypatch.setattr(R, "STATE_DIR", sandbox.state / "nope" / "deeper")

    def boom(*a, **k):
        raise OSError("read-only file system")
    monkeypatch.setattr(R.Path, "mkdir", boom)

    R.halt("AUTHENTICATION FAILURE", "OAuth session expired", "oauth")
    assert "AUTHENTICATION FAILURE" in capsys.readouterr().err


def test_a_healthy_start_clears_a_stale_marker(sandbox, monkeypatch):
    """Fixing the credential is the only step needed to recover -- there is no
    cleanup command to remember."""
    R.halt("AUTHENTICATION FAILURE", "OAuth session expired", "oauth")
    assert R.HALT_FILE.exists()

    monkeypatch.setattr(claude_cli, "preflight", lambda *a, **k: None)
    monkeypatch.setattr(claude_cli, "describe_auth", lambda: "auth: test")
    monkeypatch.setattr(R, "ask_claude", lambda p: ({"confident": False}, None))
    monkeypatch.setattr("sys.argv", ["rename_scans.py", "--now"])

    assert R.main() == 0
    assert not R.HALT_FILE.exists()
    assert R.HEARTBEAT_FILE.exists()


def test_a_credential_failure_exits_non_zero(sandbox, monkeypatch):
    """`restart: unless-stopped` turns this into a visibly restarting
    container rather than a quiet one."""
    def boom(*a, **k):
        raise claude_cli.AuthFailure("OAuth session expired", "oauth")
    monkeypatch.setattr(claude_cli, "preflight", boom)
    monkeypatch.setattr("sys.argv", ["rename_scans.py", "--now"])

    assert R.main() == 3
    assert R.HALT_FILE.exists()


def test_the_healthcheck_does_not_wait_on_the_watcher_lock(sandbox, monkeypatch):
    """The watcher holds the lock for the container's whole life, so a
    healthcheck that queued for it would never return an answer."""
    R.HEARTBEAT_FILE.touch()
    lock = R.STATE_DIR / "lock"
    monkeypatch.setattr(R, "LOCK_FILE", lock)
    held = lock.open("w")
    import fcntl
    fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)

    monkeypatch.setattr("sys.argv", ["rename_scans.py", "--healthcheck"])
    assert R.main() == 0
    held.close()
