---
name: status
description: Short project status from PROGRESS.md, git state and open assumptions
disable-model-invocation: true
---

Report the project status in Ukrainian, at most 15 lines:
- Current phase and which gate items are done or missing (from `docs/PROGRESS.md` and a quick `git status` / `git log --oneline -10`).
- The next three concrete tasks.
- Open blockers and unresolved items in `docs/assumptions.md`.
- Whether `make check-fast` currently passes (run it and quote the last lines).
Do not change any files.
