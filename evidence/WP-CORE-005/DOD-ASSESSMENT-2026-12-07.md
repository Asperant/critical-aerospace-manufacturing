# WP-CORE-005 post-merge technical DoD assessment

Accountable owner: Asrın Dündar

Assessment basis: merged WP-CORE-005 implementation PR #265 at main revision
`51eae3a33d1e64e5438833700db5b1341f7193ab`; current-main REAL validation at
`d2b341ffd93da42d00352e7975c0a57fff7e3284`; and successful exact-main CI,
projectctl-full-regression and release workflows. The campaign's historical
VALIDATING snapshot is not a live lifecycle read; current Plane state is UNKNOWN.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PENDING | Accepted hold and dispatch events and the transactional outbox exist. `ReleaseMaterialHold` still changes hold state without an event. The selected Core contract sections define no release-event name or payload, so this assessment does not infer one and FR-CORE-014 remains partial. `repo:services/manufacturing-core/src/manufacturing_core/transitions.py` `repo:services/manufacturing-core/src/manufacturing_core/command_persistence.py` `repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py` `repo:evidence/WP-CORE-005/DISPATCH-PERSISTENCE-LOCAL-2026-12-07.md` `pr:265` |
| DOD-WP-02 | PASS | Concrete Core outbox tests are now registered as `TEST-CORE-005-001/002` in the test strategy and requirement-specific RTM §19.18 links both assets to FR-CORE-014/015. Trace coverage and evidence remain `EVIDENCE_PENDING`; no requirement is promoted beyond tested scope. `repo:ci/test-strategy.json` `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `run:RUN-CORE-005-CURRENT-MAIN-20261207` |
| DOD-WP-03 | PASS | Exact main SHA `d2b341ffd93da42d00352e7975c0a57fff7e3284`: CI 47744571583, projectctl-full-regression 47744571463, release 47744571474 all succeeded. `run:47744571583` `run:47744571463` `run:47744571474` |
| DOD-WP-05 | PENDING | Real Core→JetStream→Twin acceptance covers `LotHeld.v2` using restricted runtime roles. Dispatch acceptance covers the Core PostgreSQL/outbox boundary only; no Twin dispatch consumer is registered. The release-event contract, complete event-family/consumer acceptance, AV-SCEN-07 and the Yavuz-owned WP-NORMAL broker recovery run remain open. `repo:ci/integration/test_core_outbox_twin.py` `repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py` `repo:packages/contracts/registry/core.lot-dispatch-authorized.v1.json` `repo:evidence/WP-CORE-005/DISPATCH-PERSISTENCE-LOCAL-2026-12-07.md` `run:RUN-CORE-005-CURRENT-MAIN-20261207` |
| DOD-WP-06 | PASS | Core retains health, correlation-aware structured outcomes and outbox publication-delay instrumentation. The latency metric is instrumentation only; NFR-PERF-003 benchmark acceptance is not claimed. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/src/manufacturing_core/outbox_publisher.py` `repo:tools/demo-runtime/src/cap_demo_runtime/relay.py` |
| DOD-WP-12 | PASS | Database and event assertions are disposable engineering acceptance, not real-factory observations, milestone evidence or final research results. `repo:evidence/WP-CORE-005/DISPATCH-PERSISTENCE-LOCAL-2026-12-07.md` `repo:evidence/WP-CORE-005/RUN-CORE-005-CURRENT-MAIN-20261207.json` |

## Remaining acceptance

The exact-main current validation passed one real Core/PostgreSQL/JetStream/Twin
test and five real PostgreSQL Core persistence tests. The release-event contract
gap and the dispatch consumer/full event-family acceptance remain unresolved.
The separate five-minute WP-NORMAL broker interruption scenario is owned by
Yavuz and was not run as part of this Core-local validation. No event semantics,
consumer binding, NFR pass or lifecycle transition is inferred here.
