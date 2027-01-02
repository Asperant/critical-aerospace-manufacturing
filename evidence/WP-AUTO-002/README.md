# WP-AUTO-002 — component evidence

`RUN-AUTO-002-COMPONENT-LOCAL-20270101-95B745B6/` records the exact local focused test command, source and main revisions, environment and raw test output. It is implementation evidence for the component slice only; it is not post-merge or real-service acceptance evidence.

The current candidate adds an Automation-owned effect-ledger boundary, a PostgreSQL store/migration and fail-closed pre-send handling. The current GitHub PR CI runs on the pushed candidate; its PostgreSQL integration job is skipped by the PR selector. No real Core effect reader/command submitter, production migration binding or real Temporal + Core restart run is present. `TEST-AUTO-RESTART-001`, `NFR-REL-001` and `NFR-REL-004` acceptance remains open. Do not infer VERIFIED or DONE from the local test results or merge status.

## R4/R5 fail-closed correction (2027-01-02, uncommitted when recorded)

`RUN-AUTO-002-COMPONENT-LOCAL-20270102-9E1D2E2F/` covers the demo Core adapter correction on top of `c4bf868d` (candidate tree `9e1d2e2f`, not a commit): only a canonical Core `outcome_id` is accepted (R4), and a 4xx refusal carries none (R5). It is local component coverage with fixtures and `MockTransport`: no live Core, Temporal or PostgreSQL. PR #834 CI ran only on the old pushed head, with `t1-integration` skipped. The acceptance and DoD gaps above remain open. The paragraphs above describe the earlier run and candidate.

## Post-merge repeat on `45fe42b9` (2027-01-02)

The two R4/R5 runs have different base identities:

- `RUN-AUTO-002-COMPONENT-LOCAL-20270102-9E1D2E2F/`: HEAD `c4bf868d`, before current main was merged; candidate tree `9e1d2e2f`.
- `RUN-AUTO-002-COMPONENT-LOCAL-20270102-45FE42B9/`: merge HEAD `45fe42b9`, which contains main `6790ba65`; candidate tree `8a736234` (includes the first run's files).

In both, the source and test edits were uncommitted, so `tested_revision_sha` is null. Both are component/mock coverage in a temporary, non-locked environment; no service was used. Still open: live Core/Temporal/PostgreSQL execution, `TEST-AUTO-RESTART-001`, `NFR-REL-001`, `NFR-REL-004`, DEP-095, the Core effect-read field gap, and WP DONE.
