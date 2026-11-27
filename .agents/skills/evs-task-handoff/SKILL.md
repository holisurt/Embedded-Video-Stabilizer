---
name: evs-task-handoff
description: Execute and hand off a scoped Project 16 task using repository context, explicit acceptance criteria, tests, and recorded Git evidence.
---

# Execute and hand off a task

Use for substantial Project 16 tasks and context recovery. Use specialist skills for the relevant hardware, algorithm or benchmark work. Inputs are the task assignment, AGENTS.md, CONTEXT.md, PROGRESS.md, relevant decisions, and Git state.

1. Record scope, acceptance criteria and current status. Read related code and docs, then make a short plan within the authorized scope.
2. Implement, run relevant tests, and collect actual commands, outcomes and blockers. Distinguish confirmed evidence from assumptions. Review changed paths and Git diff, including staged content when staging is authorized.
3. Update PROGRESS.md and affected technical records. Write reports/handoff/<task-id>.md with decisions, unresolved questions, actionable next steps and concise English progress bullets for the Technical Lead.
4. Record exact Git state and commit ID when available. Verify a requested push separately and report its outcome.

Done means each acceptance criterion has evidence or a named blocker, updated records are consistent, and the handoff identifies the next scoped task.
