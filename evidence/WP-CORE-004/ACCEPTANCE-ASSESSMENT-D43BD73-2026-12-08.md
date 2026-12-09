# WP-CORE-004 selected DoD assessment — current main d43bd73 — 2026-12-08

Implementation PR #178 merged at `d2753de2d6f142fca822c055a6ff6d3a809a40bf`.
Exact current main is `d43bd738e1ff60a2a6de56907f74065c72202b43`. The focused
REAL PostgreSQL acceptance ran at that exact source main.

| Selected criterion | Result | Evidence / remaining condition |
|---|---|---|
| DOD-WP-01 | PENDING | Rework history, split/merge lineage, persistence and queries exist. `ExecuteApprovedReworkDirective` lacks canonical approval lookup, lifecycle producer interface and frozen protected-command binding. |
| DOD-WP-02 | PASS | Exact-main trace validation passed 12 checks with zero findings and strict drift passed. All four requirements remain EVIDENCE_PENDING. |
| DOD-WP-03 | PASS | Exact-main CI 47995277422, projectctl-full-regression 47995277504 and release 47995277553 all passed at `d43bd738e1ff60a2a6de56907f74065c72202b43`. |
| DOD-WP-04 | PENDING | The REAL PostgreSQL suite passed 138 focused tests. Protected command authorization negatives remain unexecutable until canonical command and approval bindings exist. |
| DOD-WP-06 | PASS | Existing genealogy query telemetry and Core health evidence remain applicable. |
| DOD-WP-07 | PASS | Existing Core documentation/runbook describes relational genealogy and rework history, query boundaries and limitations. |
| DOD-WP-12 | PASS | Test fixtures and scale inputs are synthetic engineering evidence; no factory observations, final aerospace performance results or certification are claimed. |

This is a partial owner-scope assessment. DOD-WP-01 and DOD-WP-04 remain pending.
DEP-029 remains HARD/INTEGRATION@COMPONENT_READY and NOT_READY. No DONE transition
is claimed.
