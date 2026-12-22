#!/usr/bin/env python3
"""Stop hook: run `make check-fast` before the session ends and block on failure.

Exit code 2 sends stderr back to Claude and keeps the session going. The hook runs the
check at most once per stop attempt: when the harness reports `stop_hook_active` (we already
blocked once), it lets the session stop, so work that is red on purpose (test-first) or a
failure Claude cannot fix cannot trap it in a loop.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

TIMEOUT_S = 540
TAIL_LINES = 60


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        event = {}
    if event.get("stop_hook_active"):
        return 0

    root = Path(os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())).resolve()
    makefile = root / "Makefile"
    if not makefile.is_file() or "check-fast:" not in makefile.read_text(encoding="utf-8"):
        return 0

    try:
        proc = subprocess.run(
            ["make", "-s", "check-fast"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    except FileNotFoundError:
        print("stop_check: `make` not found, skipping check-fast.", file=sys.stderr)
        return 0
    except subprocess.TimeoutExpired:
        print(f"stop_check: check-fast exceeded {TIMEOUT_S}s, skipping.", file=sys.stderr)
        return 0

    if proc.returncode == 0:
        return 0
    output = (proc.stdout + proc.stderr).splitlines()
    print("make check-fast failed:", file=sys.stderr)
    print("\n".join(output[-TAIL_LINES:]), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
