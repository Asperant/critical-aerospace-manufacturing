# WP-TWIN-002 post-merge technical DoD assessment

Scope: WP-TWIN-002 selected DoD only. Product implementation is PR #275,
squash-merged at `fdc7dccd5b92b5d32a09872ab2ff5fba9a64f578`. This record binds
focused validation to that exact main revision. The requirement-level evidence
states remain pending wherever broader scenario or evaluation evidence has not
been executed.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The declared epistemic, revision/freshness, and stale/degraded projection deliverables are implemented with concrete service, persistence, worker and query references. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:tools/demo-runtime/src/cap_demo_runtime/twin_worker.py` |
| DOD-WP-02 | PASS | PR #275 updates the requirement trace realization and generated views. Current requirement evidence remains `EVIDENCE_PENDING` for FR-TWIN-003/004/005 and NFR-UX-002; this bundle records WP-scoped post-merge verification without claiming completion of AV-SCEN-01/07/09 or BENCH-PERF-CORE. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `repo:evidence/WP-TWIN-002/POST-MERGE-2026-12-07.json` |
| DOD-WP-03 | PASS | Required `ci`, `projectctl-full-regression`, and `release` workflows all succeeded on exact main SHA `fdc7dccd5b92b5d32a09872ab2ff5fba9a64f578`; run IDs are recorded in the post-merge record and CI capture. |
| DOD-WP-04 | PASS | Focused tests exercise sequence gaps, stale marking, transport lag/disconnect and recovery, persistent freshness, redelivery behavior, and stale UI presentation. The exact-main real browser acceptance and real PostgreSQL/JetStream paths passed. `repo:services/operational-twin/tests/test_projector.py` `repo:services/operational-twin/tests/test_postgres_projection.py` `repo:ci/integration/test_core_outbox_twin.py` `repo:services/command-center-web/e2e/demo-runtime.spec.ts` |
| DOD-WP-06 | PASS | The Twin worker uses the existing standard telemetry configuration; the event-consumer emits structured delivery logs with event and correlation identity; projection health exposes status, freshness and source revision; this WP adds the `twin_event_lag` gauge. `repo:packages/observability/src/cap_observability/telemetry.py` `repo:packages/event-consumer/src/cap_event_consumer/consumer.py` `repo:services/operational-twin/src/operational_twin/projector.py` `repo:tools/demo-runtime/src/cap_demo_runtime/twin_worker.py` |
| DOD-WP-07 | PASS | The operator-facing Twin README documents freshness and lag semantics. `repo:services/operational-twin/README.md` |
| DOD-WP-12 | PASS | The tests use disposable development infrastructure. No factory data, full broker-outage drill, final performance result, milestone acceptance, or research result is claimed. `repo:evidence/WP-TWIN-002/CURRENT-MAIN-VALIDATION-2026-12-07.md` `repo:evidence/WP-TWIN-002/SLICE1_EPISTEMIC_FRESHNESS.md` |

## Acceptance still pending

This assessment does not claim the five-minute broker interruption and bounded
drain drill (AV-SCEN-07 / RES-BROKER-001), BENCH-PERF-CORE evaluation, AV-SCEN-01,
AV-SCEN-09, or the later HARD MILESTONE_EXIT dependency DEP-035. Those remain at
their applicable scenario, evaluation, or milestone gates. No requirement-level
trace evidence state is promoted by this WP-scoped record.
