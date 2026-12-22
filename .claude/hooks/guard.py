#!/usr/bin/env python3
"""PreToolUse guard: block edits to files that must never be edited by hand.

Reads the hook event JSON from stdin. Exit code 2 blocks the tool call and
sends stderr back to Claude as the reason.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

BLOCKED_PREFIXES = (
    "web/src/api/generated/",  # generated from docs/openapi.json
    "data/",  # generated data, never committed or hand-edited
)
BLOCKED_FILES = (
    "docs/KNOWLEDGE_BASE.md",  # source of truth; change only through the human
    ".env",
)
ALLOWED_NAMES = (".gitkeep",)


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
    try:
        rel = path.resolve().relative_to(root).as_posix()
    except ValueError:
        return 0  # outside the project: not our concern

    if Path(rel).name in ALLOWED_NAMES:
        return 0
    if rel in BLOCKED_FILES or any(rel.startswith(p) for p in BLOCKED_PREFIXES):
        print(
            f"Blocked: '{rel}' must not be edited directly. "
            "Generated files come from their generator (OpenAPI client, data pipeline); "
            "the knowledge base changes only via the human; "
            "propose changes in docs/assumptions.md.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
