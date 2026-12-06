# WP-CORE-005 post-merge technical DoD assessment

Accountable owner: Asrın Dündar

Assessment basis: merged WP-CORE-005 PR #265 at implementation head
`f95a02677d310123d7896237db81826ef5540158`, merge revision
`51eae3a33d1e64e5438833700db5b1341f7193ab`, and successful CI,
projectctl-full-regression and release workflows on that exact main revision.
The campaign's historical VALIDATING snapshot is not a live lifecycle read;
current Plane state is UNKNOWN.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PENDING | The transactional outbox and accepted hold/dispatch events exist. `ReleaseMaterialHold` still mutates hold state without an event. The selected Core contract sections define no release-event name or payload, so this assessment does not infer one and FR-CORE-014 remains partial. `repo:services/manufacturing-core/src/manufacturing_core/transitions.py` `repo:services/manufacturing-core/src/manufacturing_core/command_persistence.py` `repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py` `repo:evidence/WP-CORE-005/DISPATCH-PERSISTENCE-LOCAL-2026-12-07.md` `pr:265` |
| DOD-WP-02 | PENDING | Trace validation passes at current main and FR-CORE-014/015 remain `EVIDENCE_PENDING`; the new dispatch persistence test is not represented by a current requirement-specific trace edge. No requirement evidence is promoted. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `run:47711091782` `pr:265` |
| DOD-WP-03 | PASS | Required main workflows succeeded at exact SHA `51eae3a33d1e64e5438833700db5b1341f7193ab`: CI 47711091782, projectctl-full-regression 47711091859 and release 47711091869. CI's real integration job passed Core PostgreSQL persistence and Core outbox-to-Twin JetStream acceptance. `run:47711091782` `run:47711091859` `run:47711091869` |
| DOD-WP-05 | PENDING | A real Core-to-JetStream-to-Twin LotHeld path is exercised in CI. The newly tested dispatch authorization event has only a Core PostgreSQL persistence/replay acceptance; the registered consumer set does not include Twin, and release-event behavior remains unspecified. Full outbox event-family and promised-consumer acceptance is therefore open. `repo:ci/integration/test_core_outbox_twin.py` `repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py` `repo:packages/contracts/registry/core.lot-dispatch-authorized.v1.json` `repo:evidence/WP-CORE-005/DISPATCH-PERSISTENCE-LOCAL-2026-12-07.md` |
| DOD-WP-06 | PASS | Core retains health, correlation-aware structured outcomes and outbox publication-delay instrumentation. The latency metric is instrumentation only; NFR-PERF-003 benchmark acceptance is not claimed. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/src/manufacturing_core/outbox_publisher.py` `repo:tools/demo-runtime/src/cap_demo_runtime/relay.py` |
| DOD-WP-12 | PASS | Database and event assertions are disposable engineering acceptance, not real-factory observations, milestone evidence or final research results. `repo:evidence/WP-CORE-005/DISPATCH-PERSISTENCE-LOCAL-2026-12-07.md` |

## Remaining acceptance

The dispatch event is atomically persisted with accepted dispatch and its
outcome; duplicate replay produces one event, and a forced outbox uniqueness
failure rolls back execution and outcome. The release-event contract gap and
full event-family/consumer acceptance remain unresolved. No event semantics or
consumer binding is inferred here, and this assessment does not authorize DONE.
