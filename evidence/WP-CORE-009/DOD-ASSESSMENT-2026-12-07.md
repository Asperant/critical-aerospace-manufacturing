# WP-CORE-009 current-main selected DoD assessment

Scope: WP-CORE-009 selected DoD only. Product implementation is PR #146,
squash-merged at `84bebc4d925e0c0c093edeb980195d0b37de4721`. This evidence refresh binds
component tests, real PostgreSQL persistence, DEP-020 consumer validation,
trace and required CI to exact current main `2f9e1a3055f72ba17e560db72ef67f121b0d4320`.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Immutable order/lot/serialized-component lifecycle records, separate execution state, forward-only migration, repository mapping, component tests and runbook exist. `repo:services/manufacturing-core/src/manufacturing_core/lifecycle.py` `repo:services/manufacturing-core/src/manufacturing_core/repository.py` `repo:services/manufacturing-core/src/manufacturing_core/migrations/0003_lifecycle.sql` `repo:services/manufacturing-core/tests/test_lifecycle.py` |
| DOD-WP-02 | PASS | Trace registry and generated evidence view validate with no findings or drift. The broader `FR-CORE-003` evidence state remains `EVIDENCE_PENDING`; this record does not promote legal-transition or full scenario coverage. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | `ci` 47731708023, `projectctl-full-regression` 47731707980, and `release` 47731708039 succeeded at exact current main `2f9e1a3055f72ba17e560db72ef67f121b0d4320`. The CI integration job was skipped by scope; focused PostgreSQL integration tests were run locally against disposable infrastructure. |
| DOD-WP-05 | PASS | Real PostgreSQL 18 migration, restricted-role and lifecycle state round-trip suite passed 28 tests. The current WP-CORE-002 consumer unit and PostgreSQL suites passed 44 tests, verifying use of the producer `LotState` contract through DEP-020. This does not claim DEP-019 runtime integration readiness or full downstream acceptance. `repo:services/manufacturing-core/tests/persistence/test_persistence.py` `repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py` |
| DOD-WP-06 | PASS | Core provides correlated structured operation/rejection logs and a database-access health surface. The lifecycle slice adds no separate NFR or metric. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/README.md` |
| DOD-WP-12 | PASS | Tests used isolated development inputs and disposable PostgreSQL; no simulated manufacturing observation is represented as factory, milestone, or final evidence. `repo:evidence/WP-CORE-009/TEST-CORE-LIFECYCLE.md` `repo:evidence/WP-CORE-009/CURRENT-MAIN-VALIDATION-2026-12-07.md` |

## Acceptance still pending

`DEP-019` is a HARD/INTEGRATION runtime gate with `DN-RT-PG` `NOT_READY`.
The `FR-CORE-003` trace evidence remains `EVIDENCE_PENDING` for broader
transition, AV-SCEN-01 and E2E-01 acceptance. Neither is promoted by this
WP-local assessment.
