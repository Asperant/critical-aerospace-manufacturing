# WP-TWIN-002 current-main technical DoD assessment

Accountable owner: Asrın Dündar. This assessment covers WP-TWIN-002 selected DoD only. The product implementation was merged by PRs #158, #229, #255, #275, #294 and #295; exact current-main focused evidence is captured at `48b9f74c292c978f684395cf9ab7e86b05ff0a84`.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Epistemic tags, revision/freshness metadata, persisted gap and transport-lag state, and read-only projection implementation are present in the Twin service and demo runtime. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:tools/demo-runtime/src/cap_demo_runtime/twin_worker.py` |
| DOD-WP-02 | PASS | FR-TWIN-003/004/005 and NFR-UX-002 point to the actual current-main run and bundle. Their requirement evidence state remains pending until broader scoped scenario/evaluation acceptance is complete. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required `ci` (47805028204), `projectctl-full-regression` (47805028027) and `release` (47805028057) succeeded on exact current main `48b9f74c292c978f684395cf9ab7e86b05ff0a84`. |
| DOD-WP-04 | PASS | Current-main real tests cover persistent projection, a Core outbox→JetStream→Twin path, and actual broker interruption/backlog recovery; the recovery test verifies persisted DEGRADED state until pending work drains and freshness recovers. The exact-main integration CI run on technical-closure SHA `501b424605a37ddc20765484c54c9045e8a030b1` also passed the real Core/Twin stale-state browser acceptance. `repo:ci/integration/test_twin_broker_recovery.py` `repo:ci/integration/test_core_outbox_twin.py` `repo:services/command-center-web/e2e/demo-runtime.spec.ts` |
| DOD-WP-06 | PASS | Existing delivery telemetry and the projection health surface retain event lag, source revision and freshness state. `repo:packages/observability/src/cap_observability/telemetry.py` `repo:packages/event-consumer/src/cap_event_consumer/consumer.py` `repo:services/operational-twin/src/operational_twin/projector.py` |
| DOD-WP-07 | PASS | Operator documentation describes the Twin freshness and event-lag semantics. `repo:services/operational-twin/README.md` |
| DOD-WP-12 | PASS | Acceptance used isolated, disposable PostgreSQL/NATS resources and generated test payloads. It makes no factory-data, aerospace certification, full outage-target, performance, milestone or research claim. `repo:evidence/WP-TWIN-002/CURRENT-MAIN-VALIDATION-48B9.md` `repo:evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-48B9-20261207.json` |

## Acceptance still pending

This WP-scoped result does not claim AV-SCEN-07's five-minute interruption/drain target, AV-SCEN-01/09, BENCH-PERF-CORE, final evaluation or later HARD MILESTONE_EXIT dependency DEP-035. Requirement evidence remains `EVIDENCE_PENDING` where those broader obligations remain open.
