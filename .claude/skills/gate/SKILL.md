---
name: gate
description: Run the verification gate for a phase, collect real evidence, update PROGRESS.md and send the gate report
argument-hint: <phase number 0-9>
disable-model-invocation: true
---

Run the gate for Phase $ARGUMENTS.

1. Read the Phase $ARGUMENTS gate in `docs/prompts/00_MASTER_PROMPT.md` (and, for Phase 1, the acceptance criteria in `docs/prompts/01_GENERATOR_PROMPT.md`).
2. Delegate an independent review to the `reviewer` subagent: the phase diff against the spec. Fix real findings, then continue.
3. Run every gate command yourself. Capture the real output. If anything fails, stop, report the failure with evidence and what you will do; do not weaken a check.
4. Update `docs/PROGRESS.md` (done, next, blockers, assumptions) and commit with a Conventional Commit message.
5. Send the gate report in Ukrainian using the template from the master prompt: what was built, evidence (commands + trimmed real output), decisions/ADRs, deviations, risks, next-phase plan and batched questions.
6. Do not start the next phase. Wait for the human to say "go".
