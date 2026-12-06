# WP-CORE-001 post-merge technical DoD assessment

Accountable owner: Asrın Dündar

Assessment basis: merged WP-CORE-001 PR #264 at implementation head
`4ee723fadda4feb80d5c115cf1b629edfdb8e529`, merge revision
`a5d1919efa1fc07baa9abee48e87ed9852f48d76`, exact-current-main CI at
`51eae3a33d1e64e5438833700db5b1341f7193ab`, and the retained local Core query
acceptance record. The campaign's historical VALIDATING snapshot is not a live
lifecycle read; current Plane state is UNKNOWN.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The canonical domain model, schema, route/visit representation, versioned query contract, fixtures and tests already exist. PR #264 adds the typed `core.order-query` v1 context boundary and its test coverage. `repo:services/manufacturing-core/src/manufacturing_core/http_context.py` `repo:services/manufacturing-core/src/manufacturing_core/query_v1.py` `repo:services/manufacturing-core/tests/test_http_context.py` `repo:evidence/WP-CORE-001/HTTP-CONTEXT-LOCAL-VERIFICATION-2026-12-07.md` `pr:264` |
| DOD-WP-02 | PENDING | Current-main trace validation passes and the three requirement rows remain `NOT_YET_EXECUTED`, which is honest. PR #264 did not update the WP requirement trace edges alongside the context-boundary implementation, so the same-PR trace obligation is not claimed. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `run:47711091782` `pr:264` |
| DOD-WP-03 | PASS | Required main workflows succeeded at exact SHA `51eae3a33d1e64e5438833700db5b1341f7193ab`: CI 47711091782, projectctl-full-regression 47711091859 and release 47711091869. CI includes the Core pure tests and the real PostgreSQL/JetStream integration job. `run:47711091782` `run:47711091859` `run:47711091869` |
| DOD-WP-05 | PENDING | The trusted context binder is an internal Core boundary only. There is no Operations BFF Core adapter or deployed HTTP route exercising the binder end to end, so actual promised-consumer usability and BFF-to-Core acceptance remain open under WP-UI-001/WP-EVT-002. The merged Core query acceptance used a disposable PostgreSQL database and did not claim a live BFF exchange. `repo:services/manufacturing-core/src/manufacturing_core/http_context.py` `repo:evidence/WP-CORE-001/HTTP-CONTEXT-LOCAL-VERIFICATION-2026-12-07.md` |
| DOD-WP-06 | PASS | Core retains its correlation-aware health and structured observability surfaces; the new boundary preserves correlation and trace context without granting identity or authorization claims. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/src/manufacturing_core/http_context.py` `repo:services/manufacturing-core/README.md` |
| DOD-WP-12 | PASS | Local PostgreSQL data is identified as disposable test acceptance. No simulated or synthetic manufacturing output is represented as factory evidence or final research evidence. `repo:evidence/WP-CORE-001/HTTP-CONTEXT-LOCAL-VERIFICATION-2026-12-07.md` |

## Remaining acceptance

The Core-owned typed context boundary is implemented and merged. The HTTP
transport adapter, server-side identity/world admission, and real Operations
BFF-to-Core consumer exchange remain outside this merged slice and must be
verified through their owning WP scope. This assessment records those gaps and
does not authorize DONE.
