"""Shared fixtures.

The modules under test are top-level scripts that read their paths from the
environment at import time, so tests redirect them by patching the module
attributes rather than by re-importing under a different environment.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import rename_scans as R


@pytest.fixture(autouse=True)
def no_ambient_credentials(monkeypatch):
    """A developer's own credentials must not decide which auth path a test sees."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Point rename_scans at throwaway scan and state directories."""
    scans = tmp_path / "scans"
    state = tmp_path / "state"
    scans.mkdir()
    state.mkdir()

    monkeypatch.setattr(R, "SCAN_DIR", scans)
    monkeypatch.setattr(R, "STATE_DIR", state)
    monkeypatch.setattr(R, "LOG_FILE", state / "renames.jsonl")
    monkeypatch.setattr(R, "SKIP_FILE", state / "skipped.jsonl")
    monkeypatch.setattr(R, "LOCK_FILE", state / "lock")
    monkeypatch.setattr(R, "HALT_FILE", state / "auth-failure.json")
    monkeypatch.setattr(R, "HEARTBEAT_FILE", state / "heartbeat")

    class Sandbox:
        def __init__(self):
            self.scans = scans
            self.state = state

        def scan(self, name="Epson_08302026161500.pdf", content=b"%PDF-1.4\n"):
            p = scans / name
            p.write_bytes(content)
            return p

        def jsonl(self, path):
            if not path.exists():
                return []
            return [json.loads(x) for x in path.read_text().splitlines() if x]

        def renames(self):
            return self.jsonl(state / "renames.jsonl")

        def skips(self):
            return self.jsonl(state / "skipped.jsonl")

    return Sandbox()


class Args:
    """Stand-in for the argparse namespace reconcile() expects."""

    def __init__(self, dry_run=False, now=True, watch=False):
        self.dry_run = dry_run
        self.now = now
        self.watch = watch


@pytest.fixture
def args():
    return Args
