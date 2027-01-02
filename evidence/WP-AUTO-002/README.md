# WP-AUTO-002 — component evidence

`RUN-AUTO-002-COMPONENT-LOCAL-20270101-95B745B6/` records the exact local focused test command, source and main revisions, environment and raw test output. It is implementation evidence for the component slice only; it is not post-merge or real-service acceptance evidence.

The current candidate adds an Automation-owned effect-ledger boundary, a PostgreSQL store/migration and fail-closed pre-send handling. The current GitHub PR CI runs on the pushed candidate; its PostgreSQL integration job is skipped by the PR selector. No real Core effect reader/command submitter, production migration binding or real Temporal + Core restart run is present. `TEST-AUTO-RESTART-001`, `NFR-REL-001` and `NFR-REL-004` acceptance remains open. Do not infer VERIFIED or DONE from the local test results or merge status.
