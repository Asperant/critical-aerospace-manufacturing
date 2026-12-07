# WP-TWIN-002 post-merge technical DoD assessment

Accountable owner: Asrın Dündar (canonical primary owner; technical evidence captured under the authorized campaign)

Scope: WP-TWIN-002 selected DoD only. Product implementation and real broker-recovery acceptance are bound to main SHA `501b424605a37ddc20765484c54c9045e8a030b1` (PR #294; recovery-test hardening PR #295). The selected DoD is evaluated at WP scope. Requirement evidence states remain pending where broader scenario or evaluation evidence has not been executed.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Epistemic tagging, persisted freshness/revision metadata, degraded state and read-only projection deliverables exist in the Twin service, durable projection, consumer and worker. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:tools/demo-runtime/src/cap_demo_runtime/twin_worker.py` |
| DOD-WP-02 | PASS | Trace edges and generated views preserve the implementation links and current honest evidence dispositions for FR-TWIN-003/004/005 and NFR-UX-002. Exact-main validation is recorded separately; no requirement evidence state is overstated. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `repo:evidence/WP-TWIN-002/POST-MERGE-2026-12-07.json` |
| DOD-WP-03 | PASS | Required `ci` (47781777713), `projectctl-full-regression` (47781777656) and `release` (47781777666) all succeeded on exact main SHA `501b424605a37ddc20765484c54c9045e8a030b1`. The earlier CI failure on 676c70f was fixed in PR #295 before this fresh exact-main run. |
| DOD-WP-04 | PASS | Real isolated tests exercise broker disconnection/reconnection, delayed ACK redelivery, durable backlog drain, persisted DEGRADED freshness until both pending counters reach zero, exact ledger/projection counts and stale UI presentation. The updated broker-recovery test passed twice locally and in exact-main CI. `repo:ci/integration/test_twin_broker_recovery.py` `repo:ci/integration/test_core_outbox_twin.py` `repo:services/command-center-web/e2e/demo-runtime.spec.ts` |
| DOD-WP-06 | PASS | Existing standard telemetry and structured consumer delivery records preserve event/correlation identity; the projection health surface reports status, freshness and source revision, with the `twin_event_lag` gauge. `repo:packages/observability/src/cap_observability/telemetry.py` `repo:packages/event-consumer/src/cap_event_consumer/consumer.py` `repo:services/operational-twin/src/operational_twin/projector.py` `repo:tools/demo-runtime/src/cap_demo_runtime/twin_worker.py` |
| DOD-WP-07 | PASS | The operator README documents Twin freshness and event-lag semantics. `repo:services/operational-twin/README.md` |
| DOD-WP-12 | PASS | Acceptance used disposable development PostgreSQL and JetStream resources. It makes no factory-data, aerospace certification, full outage-target, final performance, milestone or research claim. `repo:evidence/WP-TWIN-002/CURRENT-MAIN-VALIDATION-501B424.md` `repo:evidence/WP-TWIN-002/SLICE1_EPISTEMIC_FRESHNESS.md` |

## Acceptance still pending

This WP-scoped evidence does not claim AV-SCEN-07's five-minute interruption/bounded-drain target, AV-SCEN-01, AV-SCEN-09, BENCH-PERF-CORE, final evaluation, or the later HARD MILESTONE_EXIT dependency DEP-035. Those remain at their applicable scenario, evaluation or milestone gates. No requirement-level trace evidence state is promoted by this record.
