---
name: phase-plan
description: Plan one phase of the project from the master prompt and wait for approval before writing code
argument-hint: <phase number 0-9>
disable-model-invocation: true
---

Plan Phase $ARGUMENTS. Do not write or change code in this step.

1. Read `CLAUDE.md`, `docs/PROGRESS.md`, the Phase $ARGUMENTS row and surrounding sections of `docs/prompts/00_MASTER_PROMPT.md`, the matching KB sections, and existing ADRs. For Phase 1 also read `docs/prompts/01_GENERATOR_PROMPT.md` completely.
2. Inspect the current repo state (what already exists, what the last gate reported).
3. Produce a plan of at most 40 lines:
   - Ordered tasks, each with the files it creates or changes and the test or check that proves it (tests first where practical).
   - Which tasks go to which subagent, and which can run in parallel without touching the same files.
   - Risks, open assumptions (with the decision you propose), and anything that needs a human answer (batched into one question list; skip it if there is none).
   - The exact gate commands you will run at the end.
4. Stop and wait for the human to approve or adjust the plan.
