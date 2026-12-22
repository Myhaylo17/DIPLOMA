"""Tests for the Claude Code hooks in .claude/hooks (guard and stop check)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / ".claude" / "hooks"


def run_hook(
    script: str, event: dict[str, object], project_dir: Path = ROOT
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(HOOKS / script)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project_dir)},
        check=False,
        timeout=60,
    )


def guard(tool: str, **tool_input: object) -> subprocess.CompletedProcess[str]:
    return run_hook("guard.py", {"tool_name": tool, "tool_input": tool_input})


@pytest.mark.parametrize(
    "path",
    [
        "docs/KNOWLEDGE_BASE.md",
        "docs/knowledge_base.md",
        "DOCS/Knowledge_Base.md",
        "data/raw/x.parquet",
        "DATA/raw/x.parquet",
        "web/src/api/generated/schema.ts",
        "WEB/SRC/API/GENERATED/schema.ts",
        ".env",
    ],
)
@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
def test_guard_blocks_protected_paths(tool: str, path: str) -> None:
    result = guard(tool, file_path=str(ROOT / path))
    assert result.returncode == 2, result.stderr
    assert "Blocked" in result.stderr


def test_guard_blocks_notebook_path() -> None:
    result = guard("NotebookEdit", notebook_path=str(ROOT / "data" / "n.ipynb"))
    assert result.returncode == 2


@pytest.mark.parametrize(
    "path",
    [
        ".env.example",
        "docs/assumptions.md",
        "src/kpitree/data_helpers.py",
        "web/src/data/table.ts",
        "data/.gitkeep",
    ],
)
def test_guard_allows_normal_paths(path: str) -> None:
    assert guard("Edit", file_path=str(ROOT / path)).returncode == 0


def test_guard_ignores_paths_outside_project() -> None:
    assert guard("Edit", file_path=str(ROOT.parent / "elsewhere" / "data" / "x")).returncode == 0


@pytest.mark.parametrize(
    "command",
    [
        "echo x >> docs/KNOWLEDGE_BASE.md",
        "sed -i 's/a/b/' docs/knowledge_base.md",
        "rm -rf web/src/api/generated",
        "rm -rf web\\src\\api\\generated",
        "echo SECRET=1 > .env",
        "tee .env < /dev/null",
        "cd /tmp && rm -rf web/src/api/generated && echo done",
        "ls && echo x | tee docs/KNOWLEDGE_BASE.md",
        "FOO=1 rm docs/KNOWLEDGE_BASE.md",
        "cat > docs/KNOWLEDGE_BASE.md <<'EOF'\nnew\nEOF",
    ],
)
def test_guard_blocks_shell_writes(command: str) -> None:
    result = guard("Bash", command=command)
    assert result.returncode == 2, result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "make data TIER=T",
        "ls data/raw",
        "cat docs/KNOWLEDGE_BASE.md",
        "grep -n lever docs/KNOWLEDGE_BASE.md",
        "cp .env.example .env.local",
        "uv run kpitree-gen generate --tier T --out data",
        "git commit -m 'note: never rm docs/KNOWLEDGE_BASE.md or write to .env'",
        "python - <<'EOF'\nopen('n.md', 'w').write('mentions web/src/api/generated and .env')\nEOF",
        "git commit -q -F - <<'EOF'\nfix: guard blocks > .env and rm docs/KNOWLEDGE_BASE.md\nEOF",
    ],
)
def test_guard_allows_ordinary_shell(command: str) -> None:
    assert guard("Bash", command=command).returncode == 0


def test_guard_tolerates_malformed_input() -> None:
    result = subprocess.run(
        [sys.executable, "-I", str(HOOKS / "guard.py")],
        input="not json",
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0


needs_make = pytest.mark.skipif(shutil.which("make") is None, reason="make not installed")


def make_project(tmp_path: Path, recipe: str) -> Path:
    (tmp_path / "Makefile").write_text(f"check-fast:\n\t{recipe}\n", encoding="utf-8")
    return tmp_path


@needs_make
def test_stop_check_blocks_on_failure_once(tmp_path: Path) -> None:
    project = make_project(tmp_path, "@echo boom; exit 1")
    first = run_hook("stop_check.py", {}, project)
    assert first.returncode == 2
    assert "boom" in first.stderr
    # The harness sets stop_hook_active after we blocked once: never loop.
    again = run_hook("stop_check.py", {"stop_hook_active": True}, project)
    assert again.returncode == 0


@needs_make
def test_stop_check_passes_when_green(tmp_path: Path) -> None:
    project = make_project(tmp_path, "@exit 0")
    assert run_hook("stop_check.py", {}, project).returncode == 0


def test_stop_check_skips_without_makefile(tmp_path: Path) -> None:
    assert run_hook("stop_check.py", {}, tmp_path).returncode == 0
