# WP-CORE-002 post-merge technical DoD assessment

Scope: WP-CORE-002 selected DoD only. The implementation is PR #149, merged at
d5d72e01fc0f1d8480d20b7538b59b7b4f0f9b46. This follow-up records current-main
trace and PostgreSQL evidence at 496d0be64cf6a29c16be2258d86ed16c962f34bd.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The transition guard, hold/release handlers, negative suite and repository references exist. repo:services/manufacturing-core/src/manufacturing_core/transitions.py repo:services/manufacturing-core/tests/test_transitions.py repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py repo:evidence/WP-CORE-002/TEST-CORE-STATEMACHINE.md pr:149 |
| DOD-WP-02 | PASS | The same follow-up updates the canonical FR-CORE-003/007/008 trace records and regenerates the trace registry/views. Requirement evidence remains EVIDENCE_PENDING, with no AV/E2E completion promoted. repo:docs/03_Requirements_Traceability_Matrix.md repo:traceability/trace_edges.yaml repo:traceability/generated/evidence_coverage.csv repo:evidence/WP-CORE-002/TEST-CORE-STATEMACHINE.md |
| DOD-WP-03 | PASS | Required workflows succeeded at exact source SHA 496d0be64cf6a29c16be2258d86ed16c962f34bd: ci 47718500925, projectctl-full-regression 47718500864, release 47718500849. repo:evidence/WP-CORE-002/POST-MERGE-2026-12-07.json |
| DOD-WP-04 | PASS | 44 focused tests cover legal matrix edges, illegal/terminal rejection, resource/hold/dispatch guards, authorization denial and real PostgreSQL rollback paths. repo:services/manufacturing-core/tests/test_transitions.py repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py repo:evidence/WP-CORE-002/TEST-CORE-STATEMACHINE.md |
| DOD-WP-06 | PASS | Core transition outcomes retain correlation-aware structured observability and the service health surface. repo:services/manufacturing-core/src/manufacturing_core/observability.py repo:services/manufacturing-core/README.md |
| DOD-WP-07 | PASS | Core command, migration and transition behavior and operational boundaries are documented. repo:services/manufacturing-core/README.md |
| DOD-WP-12 | PASS | PostgreSQL data is disposable test data only. No factory, AV-SCEN-01, E2E-01 or final research claim is made. repo:evidence/WP-CORE-002/TEST-CORE-STATEMACHINE.md |

## Remaining acceptance

The selected WP DoD is assessed against its local Core deliverables. Later-stage
DEP-019, DEP-028, DEP-039 and DEP-082 integration acceptance and the broader
AV-SCEN-01/E2E-01 consumer paths remain open at their respective gates. This
assessment makes no INTEGRATION_READY or downstream readiness claim.
