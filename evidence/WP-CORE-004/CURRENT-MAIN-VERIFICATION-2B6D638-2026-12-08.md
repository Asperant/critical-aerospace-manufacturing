# WP-CORE-004 current-main verification — 2026-12-08

Owner: Asrın Dündar. Exact current main: `2b6d638edb8fad949fb12b972fdea40c205c5e6b`. Implementation PR #178 merged as `d2753de2d6f142fca822c055a6ff6d3a809a40bf`.

## Exact-main CI and trace

- `ci` run 47988896076 — SUCCESS at `2b6d638edb8fad949fb12b972fdea40c205c5e6b`; t1-unit, t1-static, t1-contract and aggregate `ci-gate` passed; t1-integration was skipped by evidence-only changed-scope selection.
- `projectctl-full-regression` run 47988896145 — SUCCESS at `2b6d638edb8fad949fb12b972fdea40c205c5e6b`.
- `release` run 47988896158 — SUCCESS at `2b6d638edb8fad949fb12b972fdea40c205c5e6b`.
- `cap_trace validate --json` — PASS, 12 checks and zero findings.
- `cap_trace drift --strict` — PASS; no drift between `traceability/trace_edges.yaml` and docs/03 §17.
- `projectctl context WP-CORE-004` — Asrın owner; requirements FR-CORE-009/010/011/012; selected DoD 01/02/03/04/06/07/12.
- `projectctl startability WP-CORE-004` — STARTABLE; no HARD+START blocker. DEP-029 is HARD/INTEGRATION@COMPONENT_READY and NOT_READY.
- `projectctl check-done WP-CORE-004` — UNKNOWN only for DOD-WP-01 and DOD-WP-04; no artifact hash mismatch.

## Reused REAL PostgreSQL acceptance

At source main `3b963221a85c652cb5f34100b35e4e54fb07b9b7`, the focused rework, split/merge lineage, persistence and genealogy-query suite passed 138 tests against disposable PostgreSQL 18.6 in 33.72 seconds. The separate WP-NORMAL query sanity run passed in 12.91 seconds: 30 ancestry queries over 1,000 terminal lots (median 2.479 ms, p95 3.864 ms, max 4.315 ms) and 30 equipment-exposure queries over 100 equipment identities (median 0.566 ms, p95 1.035 ms, max 1.173 ms). These are synthetic local sanity measurements.

Exact comparison confirms the WP-CORE-004 genealogy/rework implementation and test paths in that run are unchanged through `2b6d638edb8fad949fb12b972fdea40c205c5e6b`. The full current-main CI unit/static/contract suite passed at `2b6d638edb8fad949fb12b972fdea40c205c5e6b`; the exact-main integration job was skipped by scope. The previous run record preserves the disposable database/container setup and cleanup.

## Acceptance boundary

`ExecuteApprovedReworkDirective` remains absent. The canonical trace and current docs explicitly identify missing authoritative approval lookup, lifecycle transition producer interface, and frozen protected-command contract. The 138-test run does not claim protected rework execution, its authorization negatives, DEP-029 integrated producer acceptance, AV-SCEN-01, BENCH-E2E-001, BENCH-RQ1-001, EV-L5 completion, or real-factory results. No semantics were inferred from the command's name.
