# Video Vault: AI-DLC documents

These documents describe Video Vault the way an **AI-Driven Development Life Cycle (AI-DLC)** project
would have produced them: intent and requirements first, then design, then operations. They were
written *after* the first version was built (reverse-engineered from the code and the build history,
November 2026), so they also record what we learned the hard way.

**Use them for the next feature:** start a new round of Inception by adding an intent to
[`01-inception/intent.md`](01-inception/intent.md), answer the AI's questions, add the stories and a
unit of work, and record design decisions before code is written.

## Map

| Phase | Document | What it answers |
|---|---|---|
| Inception | [intent.md](01-inception/intent.md) | Why this exists, for whom, what success looks like |
| | [requirements.md](01-inception/requirements.md) | Functional and quality requirements (cost, reliability, privacy) |
| | [user-stories.md](01-inception/user-stories.md) | Stories with acceptance criteria |
| | [units-of-work.md](01-inception/units-of-work.md) | The five independently buildable units and the bolts used to build them |
| | [clarifying-questions.md](01-inception/clarifying-questions.md) | The questions the AI should ask before building, with the answers given |
| Construction | [domain-model.md](02-construction/domain-model.md) | Entities, tables, relationships |
| | [architecture.md](02-construction/architecture.md) | Components, request and background flows, model calls |
| | [decisions.md](02-construction/decisions.md) | Design decisions (ADRs) with reasons and trade-offs |
| | [test-plan.md](02-construction/test-plan.md) | What must be tested, what was verified, what has no automated test yet |
| Operations | [runbook.md](03-operations/runbook.md) | Install, configure, run, back up, recover |
| | [monitoring.md](03-operations/monitoring.md) | What can go wrong in production and how to spot it |
| | [learnings.md](03-operations/learnings.md) | Incidents and rework from v1, and the requirement each one should have been |

## Status (v1.2)

- Units U1–U5 (v1), **U6 Learning** (v1.1), **U7 Infographics** (v1.2) and **U8 Articles & papers** (v1.3) and **U9 Incremental learning** (v1.4) are built and in use.
- **82 automated tests** (`pytest`), all passing. Some older checks are still only hand-verified; see the test plan.
