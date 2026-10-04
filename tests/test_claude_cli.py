"""The auth seam.

These tests are built from envelopes captured from the real CLI, not invented.
The oauth-expired case in particular is the exact shape that went unnoticed for
eleven days: exit code 1, an empty stderr, and the explanation on stdout.
"""

import json
import subprocess

import pytest

import claude_cli


def envelope(**over):
    base = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "",
        "api_error_status": None,
        "terminal_reason": "end_turn",
    }
    base.update(over)
    return json.dumps(base)


class FakeProc:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


@pytest.fixture
def run_returns(monkeypatch):
    def install(proc):
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: proc)
    return install


# --- classification --------------------------------------------------------

@pytest.mark.parametrize("message", [
    "Failed to authenticate: OAuth session expired and could not be refreshed",
    "Invalid API key - please run /login",
    "authentication_error: invalid bearer token",
    "Your credit balance is too low to access the Anthropic API",
])
def test_auth_messages_are_recognised(message):
    assert claude_cli._classify(message, None)


@pytest.mark.parametrize("status", [401, 402, 403])
def test_auth_statuses_are_recognised(status):
    assert claude_cli._classify("", status)


@pytest.mark.parametrize("message,status", [
    ("Overloaded", 529),
    ("Internal server error", 500),
    ("prompt is too long", 400),
    ("", None),
])
def test_ordinary_errors_are_not_auth(message, status):
    assert not claude_cli._classify(message, status)


# --- the regression --------------------------------------------------------

def test_expired_oauth_raises_instead_of_becoming_a_per_file_reason(run_returns):
    """The captured failure: exit 1, empty stderr, message on stdout.

    The old code reported this as 'claude exit 1: ' -- an empty reason, because
    it only ever looked at stderr -- and logged it as a per-file skip.
    """
    run_returns(FakeProc(
        returncode=1,
        stdout=envelope(
            is_error=True,
            terminal_reason="api_error",
            result="Failed to authenticate: OAuth session expired and "
                   "could not be refreshed",
        ),
        stderr="",
    ))
    with pytest.raises(claude_cli.AuthFailure) as exc:
        claude_cli.ask_json("hi", cwd=".")
    assert "OAuth session expired" in str(exc.value)


def test_non_auth_api_error_stays_a_per_file_reason(run_returns):
    run_returns(FakeProc(
        returncode=1,
        stdout=envelope(is_error=True, terminal_reason="api_error",
                        result="Overloaded", api_error_status=529),
    ))
    data, reason = claude_cli.ask_json("hi", cwd=".")
    assert data is None
    assert "Overloaded" in reason


def test_auth_failure_detected_even_without_a_json_envelope(run_returns):
    """Older CLI builds, or a crash before the envelope is emitted."""
    run_returns(FakeProc(returncode=1, stdout="Invalid API key", stderr=""))
    with pytest.raises(claude_cli.AuthFailure):
        claude_cli.ask_json("hi", cwd=".")


# --- normal operation ------------------------------------------------------

def test_success_returns_parsed_json(run_returns):
    run_returns(FakeProc(stdout=envelope(result='{"confident": true, "detail": "X"}')))
    data, reason = claude_cli.ask_json("hi", cwd=".")
    assert reason is None
    assert data == {"confident": True, "detail": "X"}


def test_json_is_found_even_when_the_model_adds_prose(run_returns):
    run_returns(FakeProc(stdout=envelope(
        result='Sure, here you go:\n{"confident": false}\nHope that helps.')))
    data, reason = claude_cli.ask_json("hi", cwd=".")
    assert reason is None
    assert data == {"confident": False}


def test_reply_without_json_is_a_reason_not_a_crash(run_returns):
    run_returns(FakeProc(stdout=envelope(result="I could not read this scan.")))
    data, reason = claude_cli.ask_json("hi", cwd=".")
    assert data is None
    assert "no JSON" in reason


def test_timeout_is_a_per_file_reason(monkeypatch):
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="claude", timeout=1)
    monkeypatch.setattr(subprocess, "run", boom)
    data, reason = claude_cli.ask_json("hi", cwd=".")
    assert (data, reason) == (None, "timeout")


# --- which credential is in play -------------------------------------------

def test_api_key_wins_over_a_mounted_oauth_session(tmp_path, monkeypatch):
    (tmp_path / ".credentials.json").write_text("{}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-whatever")
    assert claude_cli.auth_mode() == "api-key"


def test_oauth_is_the_fallback_when_no_key_is_set(tmp_path, monkeypatch):
    (tmp_path / ".credentials.json").write_text("{}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert claude_cli.auth_mode() == "oauth"


def test_setup_token_is_used_when_no_key_is_set(tmp_path, monkeypatch):
    (tmp_path / ".credentials.json").write_text("{}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-whatever")
    assert claude_cli.auth_mode() == "oauth-token"


def test_api_key_beats_setup_token(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-whatever")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-whatever")
    assert claude_cli.auth_mode() == "api-key"


def test_blank_setup_token_is_not_a_credential(tmp_path, monkeypatch):
    """docker-compose passes CLAUDE_CODE_OAUTH_TOKEN="" when .env leaves it unset."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "  ")
    assert claude_cli.auth_mode() == "none"


def test_describe_auth_never_reveals_the_setup_token(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-super-secret")
    described = claude_cli.describe_auth()
    assert "secret" not in described
    assert "sk-ant" not in described


def test_blank_api_key_is_not_a_credential(tmp_path, monkeypatch):
    """docker-compose passes ANTHROPIC_API_KEY="" when .env leaves it unset."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "   ")
    assert claude_cli.auth_mode() == "none"


def test_describe_auth_never_reveals_the_key(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-super-secret-value")
    described = claude_cli.describe_auth()
    assert "secret" not in described
    assert "sk-ant" not in described


# --- preflight -------------------------------------------------------------

def test_preflight_treats_a_hang_as_fatal(tmp_path, monkeypatch):
    """A rejected key makes the CLI retry silently rather than fail fast.

    A healthy trivial call answers in about three seconds, so silence past the
    preflight ceiling is never just a slow document -- it is dead credentials
    or an unreachable API, and either way nothing is going to work.
    """
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-rejected")

    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="claude", timeout=60)
    monkeypatch.setattr(subprocess, "run", boom)

    with pytest.raises(claude_cli.AuthFailure) as exc:
        claude_cli.preflight(timeout=60)
    assert "unreachable" in str(exc.value)


def test_preflight_fails_when_there_are_no_credentials_at_all(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(claude_cli.AuthFailure) as exc:
        claude_cli.preflight()
    assert "no credentials" in str(exc.value)


def test_preflight_passes_on_a_healthy_reply(monkeypatch, run_returns):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fine")
    run_returns(FakeProc(stdout=envelope(result="OK")))
    claude_cli.preflight()  # must not raise
