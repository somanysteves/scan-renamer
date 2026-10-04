"""Shared helper for asking Claude a question and getting JSON back.

Claude is always invoked read-only. Callers use the returned data to decide what
to do; Claude itself never gets a tool that can modify a file.

Two failure classes, deliberately kept apart:

  * Per-file failures -- a timeout, an unreadable scan, a reply that is not
    JSON. These are normal, they are the caller's problem, and they come back
    as (None, reason).
  * Credential failures -- expired OAuth, a rejected API key, an exhausted
    credit balance. These are not per-file at all: every subsequent call will
    fail the same way, and retrying just burns the file's attempt budget until
    it is blacklisted. These raise AuthFailure so the caller can stop the world.

That distinction is the whole point of this module. An earlier version folded
both into a reason string and reported credential death as "claude exit 1: "
-- exit code with an empty stderr, because the CLI prints authentication errors
to *stdout*. Scans were silently skipped for eleven days.
"""

import json
import os
import re
import subprocess
from pathlib import Path

DEFAULT_TIMEOUT = 300
# A healthy trivial call answers in about 3 seconds. A rejected API key does
# not fail fast -- the CLI retries internally and hangs -- so the preflight
# needs a ceiling far above normal but far below DEFAULT_TIMEOUT.
PREFLIGHT_TIMEOUT = int(os.environ.get("PREFLIGHT_TIMEOUT", "60"))

# Substrings that mean "your credentials are the problem, not this file".
# Matched case-insensitively against the CLI's own message.
AUTH_MARKERS = (
    "failed to authenticate",
    "oauth session expired",
    "oauth token",
    "invalid api key",
    "invalid bearer token",
    "authentication_error",
    "authentication failed",
    "please run /login",
    "run `claude login`",
    "credit balance is too low",
    "insufficient credit",
    "billing",
)
# HTTP statuses that are always a credential or entitlement problem.
AUTH_STATUSES = {401, 403, 402}


class AuthFailure(RuntimeError):
    """Credentials are dead. Nothing will work until a human intervenes."""

    def __init__(self, message: str, mode: str = ""):
        super().__init__(message)
        self.message = message
        self.mode = mode


def auth_mode() -> str:
    """Which credential the CLI will actually use, decided the same way it is.

    ANTHROPIC_API_KEY wins when set, then CLAUDE_CODE_OAUTH_TOKEN (the
    year-long token from `claude setup-token`), then the mounted OAuth session.
    Returned as a short tag so startup can say which one is in play -- the
    previous setup gave no way to tell from the outside.
    """
    if os.environ.get("ANTHROPIC_API_KEY", "").strip():
        return "api-key"
    if os.environ.get("CLAUDE_CODE_OAUTH_TOKEN", "").strip():
        return "oauth-token"
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    if (config / ".credentials.json").is_file():
        return "oauth"
    return "none"


def describe_auth() -> str:
    """One line for the startup banner. Never reveals any part of the key."""
    mode = auth_mode()
    if mode == "api-key":
        return "auth: ANTHROPIC_API_KEY (metered per token)"
    if mode == "oauth-token":
        return ("auth: CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token` "
                "(billed to the subscription; expires a year after it was made)")
    if mode == "oauth":
        config = os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")
        return f"auth: OAuth session from {config} (billed to the subscription)"
    return "auth: NONE FOUND"


def _classify(message: str, status) -> bool:
    """True if `message`/`status` describe a credential failure."""
    if status in AUTH_STATUSES:
        return True
    low = (message or "").lower()
    return any(marker in low for marker in AUTH_MARKERS)


def _invoke(prompt: str, cwd: str, timeout: int, allowed_tools: str):
    """Run `claude -p` and return (result_text, reason).

    Raises AuthFailure if the failure is a credential problem.

    Uses --output-format json so the outcome is a structured object rather than
    prose to be scraped: `is_error`, `api_error_status` and `result` tell us
    exactly what went wrong, and the model's own reply arrives in `result`
    instead of being fished out of a stream that may also contain chatter.
    """
    cmd = ["claude", "-p", prompt, "--output-format", "json"]
    if allowed_tools:
        cmd += ["--allowed-tools", allowed_tools]
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError as e:
        return None, f"could not run claude: {e}"

    # Authentication errors go to stdout, not stderr. Read both, always.
    out, err = proc.stdout.strip(), proc.stderr.strip()

    envelope = None
    if out:
        try:
            envelope = json.loads(out)
        except json.JSONDecodeError:
            envelope = None

    if isinstance(envelope, dict):
        message = str(envelope.get("result") or "").strip()
        status = envelope.get("api_error_status")
        if envelope.get("is_error"):
            if _classify(message, status):
                raise AuthFailure(message or f"HTTP {status}", auth_mode())
            reason = envelope.get("terminal_reason") or "error"
            return None, f"claude {reason}: {message[:200]}"
        if proc.returncode != 0:
            if _classify(message, status):
                raise AuthFailure(message or f"exit {proc.returncode}", auth_mode())
            return None, f"claude exit {proc.returncode}: {message[:200]}"
        return message, None

    # No parsable envelope: the CLI died before it could produce one. Fall back
    # to the raw streams, and still check them for credential failures.
    blob = f"{out}\n{err}".strip()
    if _classify(blob, None):
        raise AuthFailure(blob[:300] or "authentication failed", auth_mode())
    if proc.returncode != 0:
        return None, f"claude exit {proc.returncode}: {blob[:200]}"
    return None, f"unparsable reply: {blob[:200]}"


def ask_json(prompt: str, cwd: str, timeout: int = DEFAULT_TIMEOUT,
             allowed_tools: str = "Read"):
    """Run `claude -p` read-only and parse a JSON object out of the reply.

    Returns (data, None) on success or (None, reason) on a per-file failure.
    Callers are expected to treat a failure as "make no change". Credential
    failures do not come back as a reason -- they raise AuthFailure.
    """
    text, err = _invoke(prompt, cwd, timeout, allowed_tools)
    if err:
        return None, err

    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None, f"no JSON in reply: {text[:200]}"
    try:
        return json.loads(m.group(0)), None
    except json.JSONDecodeError as e:
        return None, f"bad JSON: {e}"


def preflight(timeout: int = PREFLIGHT_TIMEOUT) -> None:
    """Prove the credentials work before processing anything.

    Raises AuthFailure on bad credentials *or* on a timeout. Treating a timeout
    as fatal here is deliberate: a healthy trivial call takes a few seconds, so
    a minute of silence means either dead credentials that the CLI is quietly
    retrying, or an unreachable API -- and in both cases every scan we touch
    would be burned for nothing.
    """
    if auth_mode() == "none":
        raise AuthFailure(
            "no credentials: set ANTHROPIC_API_KEY or CLAUDE_CODE_OAUTH_TOKEN, "
            "or log in so that "
            f"{os.environ.get('CLAUDE_CONFIG_DIR', '~/.claude')}/.credentials.json exists",
            "none")

    text, err = _invoke("Reply with exactly: OK", cwd=os.getcwd(),
                        timeout=timeout, allowed_tools="")
    if err == "timeout":
        raise AuthFailure(
            f"no response in {timeout}s to a trivial prompt -- credentials are "
            "being rejected and retried, or the API is unreachable",
            auth_mode())
    if err:
        raise AuthFailure(f"preflight failed: {err}", auth_mode())
    if not text:
        raise AuthFailure("preflight returned an empty reply", auth_mode())
