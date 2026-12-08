# WP-CORE-004 selected DoD assessment — current main aa9d138 — 2026-12-08

Implementation PR #178 merged at d2753de2d6f142fca822c055a6ff6d3a809a40bf. Exact current main is aa9d138bd633513f78edf52383814e0136603ef3. The focused REAL PostgreSQL acceptance ran at that exact source main.

| Selected criterion | Result | Evidence / remaining condition |
|---|---|---|
| DOD-WP-01 | PENDING | Rework history, split/merge lineage, persistence and queries exist. ExecuteApprovedReworkDirective lacks canonical approval lookup, lifecycle producer interface and frozen protected-command binding. |
| DOD-WP-02 | PASS | Exact-main trace validation passed 12 checks with zero findings and strict drift passed. All four requirements remain EVIDENCE_PENDING. |
| DOD-WP-03 | PENDING | Exact-main ci and release passed, but projectctl-full-regression run 47992208214 failed because test_dependency_baseline_and_findings expected 162 PRECISION_MISSING diagnostics and observed 161. |
| DOD-WP-04 | PENDING | The REAL PostgreSQL suite passed 138 focused tests. Protected command authorization negatives remain unexecutable until canonical command and approval bindings exist. |
| DOD-WP-06 | PASS | Existing genealogy query telemetry and Core health evidence remain unchanged and applicable. |
| DOD-WP-07 | PASS | Existing Core documentation/runbook describes the relational genealogy and rework history, query boundaries and limitations. |
| DOD-WP-12 | PASS | Test fixtures and scale inputs are synthetic engineering evidence; no factory observations, final aerospace performance results or certification are claimed. |

This is a partial owner-scope assessment. DOD-WP-01, DOD-WP-03 and DOD-WP-04 remain pending. No DONE transition is claimed.
