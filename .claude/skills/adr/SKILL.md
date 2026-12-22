---
name: adr
description: Create an Architecture Decision Record in docs/adr when a design decision is made or changed
argument-hint: <short title>
---

Create `docs/adr/NNNN-<kebab-title>.md` where NNNN is the next free number. Title: $ARGUMENTS.

Use this structure (MADR, keep it under 40 lines):
- Status: proposed | accepted | superseded by NNNN
- Context: the forces and constraints, with links to KB sections
- Decision: one clear paragraph
- Consequences: positive, negative, what becomes harder
- Rejected alternatives: each with the reason

Never edit an accepted ADR; if the decision changes, write a new ADR that supersedes it and update only the old one's status line.
