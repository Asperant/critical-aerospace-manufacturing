# WP-CORE-004 selected DoD assessment — 2026-12-07

Canonical main at verification: `eaba0c1e00916ccbc6519b69c077d8f98f416a42`.
Implementation PR #178 merged as `d2753de2d6f142fca822c055a6ff6d3a809a40bf`.
Current-main run: `RUN-CORE-004-CURRENT-MAIN-20261207`.

| Selected criterion | Disposition | Evidence / remaining condition |
|---|---|---|
| DOD-WP-01 | PARTIAL | Rework history, split/merge lineage, persistence and queries exist. `ExecuteApprovedReworkDirective` remains absent because its authoritative approval lookup, lifecycle interface and frozen protected-command contract are not defined. |
| DOD-WP-02 | PASS for recorded implementation and run links | FR-CORE-009…012 point to the current implementation and this real run/bundle; trace lint and strict drift pass. Requirement evidence remains EVIDENCE_PENDING. |
| DOD-WP-03 | PASS for exact source main | `ci` 47720094476, `projectctl-full-regression` 47720094433 and `release` 47720094723 succeeded on the exact source main SHA above. |
| DOD-WP-04 | PARTIAL | 138 focused current-main tests passed, including real PostgreSQL persistence and genealogy queries. No protected execution command exists to verify. |
| DOD-WP-06 | PASS for implemented query slice | Existing correlated structured query success/failure and duration instrumentation is exercised in the genealogy query suite. |
| DOD-WP-07 | PASS for implemented slice | Core README/runbook and WP scope records describe history, query surfaces, safety boundaries and remaining bindings. |
| DOD-WP-12 | PASS | Fixtures and data are synthetic. No real factory observation or aerospace performance claim is made. |

This is an owner-local slice assessment, not a complete WP DoD certificate. The offline `projectctl check-done WP-CORE-004` result remains UNKNOWN because the current-main WP post-merge evidence record is absent. DEP-029 real-lineage integration, AV-SCEN-01, BENCH-E2E-001, BENCH-RQ1-001 and required final EV-L5 acceptance remain pending.
