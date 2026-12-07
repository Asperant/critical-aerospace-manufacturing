# WP-TWIN-002 selected technical DoD assessment — exact main `4F56E32`

This evidence recap assesses WP-TWIN-002's selected local DoD only; it is not an owner sign-off and does not claim that every linked requirement has reached final acceptance.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Epistemic tags, revision/freshness metadata, persisted gap and transport-lag state, and the read-only projection are present. Exact-main Twin local projection tests passed in CI at `4F56E32`. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:tools/demo-runtime/src/cap_demo_runtime/twin_worker.py` |
| DOD-WP-02 | PASS | FR-TWIN-003/004/005 and NFR-UX-002 bind to the exact-main run and bundle in 03 §17, the seeded trace registry and generated evidence view. Their requirement evidence states remain `EVIDENCE_PENDING` for broader scenario and evaluation obligations. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required `ci` (47931178957), `projectctl-full-regression` (47931179285) and `release` (47931178878) succeeded on exact current main `4f56e3202eb0f8614f7d09ac852b38df3ec1458f`. |
| DOD-WP-04 | PASS | Exact-main CI integration at `4f56e3202eb0f8614f7d09ac852b38df3ec1458f` (run 47931178957, job 147019791420) passed REAL integration smoke, Core outbox→JetStream→Twin projection, Twin PostgreSQL persistence, `ci/integration/test_twin_broker_recovery.py`, and Core/Twin stale-state browser acceptance. |
| DOD-WP-06 | PASS | Delivery telemetry and the projection health surface retain event lag, source revision and freshness state. `repo:packages/observability/src/cap_observability/telemetry.py` `repo:packages/event-consumer/src/cap_event_consumer/consumer.py` `repo:services/operational-twin/src/operational_twin/projector.py` |
| DOD-WP-07 | PASS | Operator documentation describes Twin freshness and event-lag semantics. `repo:services/operational-twin/README.md` |
| DOD-WP-12 | PASS | Acceptance uses disposable PostgreSQL/NATS resources and generated test payloads. No factory-data, aerospace-certification, five-minute outage-target, performance, final-evaluation or milestone-readiness claim is made. `repo:evidence/WP-TWIN-002/CURRENT-MAIN-VALIDATION-4F56E32-2026-12-08.md` `repo:evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-4F56E32-20261208.json` |

## Acceptance still pending

This selected-DoD assessment does not claim AV-SCEN-07's five-minute interruption/drain target, AV-SCEN-01/09, BENCH-PERF-CORE, final evaluation or later HARD MILESTONE_EXIT dependency DEP-035. Requirement evidence remains `EVIDENCE_PENDING` where those broader obligations remain open.
