#!/usr/bin/env python3
"""Shared helper for asking Claude a question and getting JSON back.

Claude is always invoked read-only. Callers use the returned data to decide what
to do; Claude itself never gets a tool that can modify a file.
"""

import json
import re
import subprocess

DEFAULT_TIMEOUT = 300


def ask_json(prompt: str, cwd: str, timeout: int = DEFAULT_TIMEOUT):
    """Run `claude -p` read-only and parse a JSON object out of the reply.

    Returns (data, None) on success or (None, reason) on any failure. Callers
    are expected to treat a failure as "make no change".
    """
    try:
        proc = subprocess.run(
            ["claude", "-p", prompt, "--allowed-tools", "Read"],
            cwd=cwd, capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError as e:
        return None, f"could not run claude: {e}"

    if proc.returncode != 0:
        return None, f"claude exit {proc.returncode}: {proc.stderr.strip()[:200]}"

    m = re.search(r"\{.*\}", proc.stdout, re.S)
    if not m:
        return None, f"no JSON in reply: {proc.stdout.strip()[:200]}"
    try:
        return json.loads(m.group(0)), None
    except json.JSONDecodeError as e:
        return None, f"bad JSON: {e}"
