# WP-CORE-009 current-main selected DoD assessment

Scope: WP-CORE-009 selected DoD only. Implementation PR #146 merged at `84bebc4d925e0c0c093edeb980195d0b37de4721`. This evidence refresh binds the lifecycle component and DEP-020 consumer tests to exact current main `60a8851d43560fc9061ac5fdeaee1a2f044f80eb`.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Immutable order/lot/serialized-component lifecycle records, separate execution state, forward-only migration, repository state mapping and focused tests are present. `repo:services/manufacturing-core/src/manufacturing_core/lifecycle.py` `repo:services/manufacturing-core/src/manufacturing_core/repository.py` `repo:services/manufacturing-core/src/manufacturing_core/migrations/0003_lifecycle.sql` `repo:services/manufacturing-core/tests/test_lifecycle.py` |
| DOD-WP-02 | PASS | Current-main trace lint passes at 306 requirements / 3,093 edges with no strict drift. Broader FR-CORE-003 remains EVIDENCE_PENDING; no legal-transition or full scenario coverage is promoted. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | `ci` 47769923538, `projectctl-full-regression` 47769923508 and `release` 47769923322 succeeded on exact current main `60a8851d43560fc9061ac5fdeaee1a2f044f80eb`. `repo:evidence/WP-CORE-009/CURRENT-MAIN-VALIDATION-60A8851.md` |
| DOD-WP-05 | PASS | Real PostgreSQL 18.6 migration, restricted-role and lifecycle-state persistence passed 28 tests. Existing WP-CORE-002 consumer unit and PostgreSQL tests passed 44 tests through DEP-020. DEP-019 runtime readiness and broader downstream acceptance remain pending. `repo:services/manufacturing-core/tests/persistence/test_persistence.py` `repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py` |
| DOD-WP-06 | PASS | Core structured operation/rejection logs and database health surface remain present; this lifecycle slice adds no separate NFR claim. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/README.md` |
| DOD-WP-12 | PASS | Tests used isolated generated inputs and disposable PostgreSQL. No factory observation, production result or research finding is claimed. `repo:evidence/WP-CORE-009/RUN-CORE-009-CURRENT-MAIN-60A8851.json` |

## Acceptance still pending

DEP-019 remains HARD/INTEGRATION with `DN-RT-PG` NOT_READY. FR-CORE-003 broader transition, AV-SCEN-01 and E2E-01 acceptance remains EVIDENCE_PENDING. This WP-local assessment does not promote those states or claim DONE.
