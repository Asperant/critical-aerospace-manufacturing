# WP-TWIN-002 selected-DoD evidence assessment — 2026-12-07

This is a technical evidence assessment for the selected WP-TWIN-002 DoD. It is derived from repository state and successful CI runs; it is not an owner comment or a claim that every linked requirement has reached final acceptance.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Epistemic tags, revision/freshness metadata, persisted gap and transport-lag state, and read-only projection implementation are present in the Twin service and demo runtime. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:tools/demo-runtime/src/cap_demo_runtime/twin_worker.py` |
| DOD-WP-02 | PASS | The WP's four requirements are bound to the current run and bundle in 03 §17 and the seeded trace registry/views. Their acceptance states remain `EVIDENCE_PENDING` for the broader scenario and evaluation obligations. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | `ci` (47844558218), `projectctl-full-regression` (47844558406) and `release` (47844558405) all succeeded on exact current main `66272f5c5474afd9bf809a1606bc2e9d43ad2997`. |
| DOD-WP-04 | PASS | Exact-source main CI `02594bda79ba2714f5729ecaddfe08821e520336` ran real integration smoke (**5 passed**, including JetStream interruption/recovery), Core outbox→Twin integration (**2 passed**), Twin PostgreSQL projection integration (**6 passed**) and the real stale-state demo acceptance (**OVERALL PASS**). `repo:ci/integration/test_twin_broker_recovery.py` `repo:ci/integration/test_core_outbox_twin.py` `repo:services/command-center-web/e2e/demo-runtime.spec.ts` |
| DOD-WP-06 | PASS | Existing delivery telemetry and projection health preserve event lag, source revision and freshness state. `repo:packages/observability/src/cap_observability/telemetry.py` `repo:packages/event-consumer/src/cap_event_consumer/consumer.py` `repo:services/operational-twin/src/operational_twin/projector.py` |
| DOD-WP-07 | PASS | Operator documentation describes Twin freshness and event-lag semantics. `repo:services/operational-twin/README.md` |
| DOD-WP-12 | PASS | Acceptance used generated test payloads and disposable infrastructure. It makes no factory-data, certification, five-minute outage-target, performance, final-evaluation or milestone-readiness claim. `repo:evidence/WP-TWIN-002/CURRENT-MAIN-VALIDATION-66272.md` `repo:evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-02594-20261207.json` |

## Acceptance still pending

This selected-DoD assessment does not claim AV-SCEN-07's five-minute interruption/drain target, AV-SCEN-01/09, BENCH-PERF-CORE, final evaluation or later HARD MILESTONE_EXIT dependency DEP-035. Requirement evidence remains `EVIDENCE_PENDING` where those broader obligations remain open.
