# WP-CORE-004 selected DoD assessment — 2026-12-08

Source main: `3b963221a85c652cb5f34100b35e4e54fb07b9b7`. Implementation PR #178 merge: `d2753de2d6f142fca822c055a6ff6d3a809a40bf`. Current-main run: `RUN-CORE-004-CURRENT-MAIN-3B96322-20261208`.

| Selected criterion | Result | Evidence / remaining condition |
|---|---|---|
| DOD-WP-01 | PENDING | Append-only rework history, split/merge lineage, persistence and query deliverables exist. `ExecuteApprovedReworkDirective` does not: its authoritative approval lookup, lifecycle producer interface and protected-command binding are not specified. |
| DOD-WP-02 | PASS | Current trace edges and generated evidence coverage bind the actual current-main run and EvidenceBundle while keeping all four requirements at `EVIDENCE_PENDING`; trace lint and strict drift pass. |
| DOD-WP-03 | PASS | `ci` 47974279254, `projectctl-full-regression` 47974279229 and `release` 47974279209 succeeded on exact source main `3b963221a85c652cb5f34100b35e4e54fb07b9b7`. |
| DOD-WP-04 | PENDING | The real PostgreSQL run passed 138 focused tests, including invalid rework, split/merge, persistence, replay/history and genealogy-query paths. Protected rework command authorization failures cannot be exercised until the canonical command and approval binding exist. |
| DOD-WP-06 | PASS | Genealogy queries emit structured operation/outcome/duration records with correlation IDs, and the Core health surface checks runtime database access. The focused query suite ran on the current main. |
| DOD-WP-07 | PASS | The Core README/runbook describes the relational genealogy and rework history, query boundaries and limitations; this report records the current run and unresolved binding. |
| DOD-WP-12 | PASS | The test fixtures and scale dataset are synthetic. No factory observation, final aerospace performance result or certification is claimed. |

This is an exact-main, partial-scope assessment. `DOD-WP-01` and `DOD-WP-04` remain pending, so this package is not certified complete and no DONE transition is claimed.
