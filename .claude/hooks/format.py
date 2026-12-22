#!/usr/bin/env python3
"""PostToolUse formatter: keep edited files formatted without relying on the model.

Python files go through ruff (via uv); files under web/ go through prettier.
Failures are swallowed on purpose: formatting must never block the work.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

WEB_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".css", ".json", ".html"}


def run(cmd: list[str], cwd: Path) -> None:
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(cmd, cwd=cwd, timeout=45, check=False, capture_output=True)


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    raw_path = (event.get("tool_input") or {}).get("file_path")
    if not raw_path:
        return 0

    root = Path(os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())).resolve()
    path = Path(raw_path)
    if not path.is_absolute():
        path = root / path
    if not path.is_file():
        return 0
    try:
        rel = path.resolve().relative_to(root)
    except ValueError:
        return 0

    if path.suffix == ".py" and shutil.which("uv"):
        run(["uv", "run", "--quiet", "ruff", "check", "--fix", "--quiet", str(path)], root)
        run(["uv", "run", "--quiet", "ruff", "format", "--quiet", str(path)], root)
    elif (
        rel.parts
        and rel.parts[0] == "web"
        and "generated" not in rel.parts
        and path.suffix in WEB_SUFFIXES
        and shutil.which("pnpm")
    ):
        prettier = ["pnpm", "--dir", "web", "exec", "prettier", "--write", "--ignore-unknown"]
        run([*prettier, str(path)], root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
