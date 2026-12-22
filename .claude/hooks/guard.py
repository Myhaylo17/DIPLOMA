#!/usr/bin/env python3
"""PreToolUse guard: block edits to files that must never be edited by hand.

Reads the hook event JSON from stdin. Exit code 2 blocks the tool call and
sends stderr back to Claude as the reason.

Coverage:
- File tools (Edit, Write, MultiEdit, NotebookEdit): every protected path, compared
  case-insensitively because Windows and macOS file systems are.
- Bash: a conservative check that blocks a shell write (redirect, sed -i, tee, mv, cp, rm, ...)
  naming a protected file. `data/` is left out here because the generator and ETL legitimately
  write there through `make`; the shell cannot be fully policed, so this is a safety net.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# Compared case-insensitively (everything below is casefolded).
BLOCKED_PREFIXES = (
    "web/src/api/generated/",  # generated from docs/openapi.json
    "data/",  # generated data, never committed or hand-edited
)
BLOCKED_FILES = (
    "docs/knowledge_base.md",  # source of truth; change only through the human
    ".env",
)
ALLOWED_NAMES = (".gitkeep",)

# Protected targets that shell commands must not write to (data/ excluded, see module docstring).
SHELL_TARGETS = (
    r"docs/knowledge_base\.md",
    r"web/src/api/generated",
    r"(?<![\w./-])\.env(?![\w.-])",
)
TARGET = "(?:" + "|".join(SHELL_TARGETS) + ")"
TARGET_RE = re.compile(TARGET, re.IGNORECASE)
# A redirect whose destination is a protected file.
SHELL_REDIRECT = re.compile(r">>?\s*['\"]?" + TARGET, re.IGNORECASE)
# A command that writes to its arguments, as the first word of a simple command.
SHELL_WRITER = re.compile(
    r"^(?:\w+=\S*\s+)*(?:sudo\s+)?"
    r"(?:sed\s+-\S*i|perl\s+-\S*i|tee|mv|cp|rm|truncate|dd|install)\b",
    re.IGNORECASE,
)
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?\n\s*\2\b", re.DOTALL)
SHELL_SEPARATORS = re.compile(r"&&|\|\||[;|\n]")

REASON = (
    "Generated files come from their generator (OpenAPI client, data pipeline); "
    "the knowledge base changes only via the human; "
    "propose changes in docs/assumptions.md."
)


def check_path(raw_path: str, root: Path) -> str | None:
    path = Path(raw_path)
    if not path.is_absolute():
        path = root / path
    try:
        rel = path.resolve().relative_to(root).as_posix()
    except ValueError:
        return None  # outside the project: not our concern
    folded = rel.casefold()
    if Path(folded).name in ALLOWED_NAMES:
        return None
    if folded in BLOCKED_FILES or any(folded.startswith(p) for p in BLOCKED_PREFIXES):
        return f"Blocked: '{rel}' must not be edited directly. {REASON}"
    return None


def check_shell(command: str) -> str | None:
    """Block a simple command that writes to a protected file.

    Heredoc bodies are data, not commands, so they are dropped first: a commit message or a
    progress note may mention a protected path without touching it.
    """
    normalized = HEREDOC.sub("", command.replace("\\", "/"))
    for segment in SHELL_SEPARATORS.split(normalized):
        text = segment.strip()
        if SHELL_REDIRECT.search(text) or (SHELL_WRITER.match(text) and TARGET_RE.search(text)):
            return f"Blocked: shell command writes to a protected file. {REASON}"
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    tool_input = event.get("tool_input") or {}
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())).resolve()

    message: str | None = None
    if event.get("tool_name") == "Bash":
        command = tool_input.get("command")
        if isinstance(command, str):
            message = check_shell(command)
    else:
        raw_path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if isinstance(raw_path, str) and raw_path:
            message = check_path(raw_path, root)

    if message:
        print(message, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
