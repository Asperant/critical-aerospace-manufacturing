# WP-CORE-005 post-merge technical DoD assessment

Accountable owner: Asrın Dündar

Assessment basis: merged WP-CORE-005 implementation PR #265 at main revision
`51eae3a33d1e64e5438833700db5b1341f7193ab`; dispatch JetStream test PR #299 at
merge revision `fc09dda1b3c3ba319c035e72b863267e35301a9a`; current-main REAL
validation at `0de38fdd2a45a63240e00e4e327807b235d5601d`; and successful exact-main
CI, projectctl-full-regression and release workflows.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PENDING | Accepted hold and dispatch events and transactional outbox exist. `ReleaseMaterialHold` changes hold state without an event. The selected Core contract sections define no release-event name or payload, so this assessment does not infer one and FR-CORE-014 remains partial. `repo:services/manufacturing-core/src/manufacturing_core/transitions.py` `repo:services/manufacturing-core/src/manufacturing_core/command_persistence.py` `repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py` `pr:265` |
| DOD-WP-02 | PASS | Concrete Core outbox tests are registered as `TEST-CORE-005-001/002` in the test strategy and requirement-specific RTM §19.18 links both assets to FR-CORE-014/015. Current-main trace validation passes; tested scope is not broadened. `repo:ci/test-strategy.json` `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `run:RUN-CORE-005-CURRENT-MAIN-0DE38FD-20261208` |
| DOD-WP-03 | PASS | Exact main SHA `0de38fdd2a45a63240e00e4e327807b235d5601d`: CI 47999483205, projectctl-full-regression 47999483254, and release 47999483245 all succeeded. Focused real integration and persistence suites also passed at this source SHA. `run:47999483205` `run:47999483254` `run:47999483245` `run:RUN-CORE-005-CURRENT-MAIN-0DE38FD-20261208` |
| DOD-WP-05 | PENDING | Real Core→JetStream→Twin acceptance covers `LotHeld.v2` using restricted runtime roles. Dispatch acceptance covers Core PostgreSQL/outbox and JetStream publication, but no production Twin dispatch consumer is registered. The release-event contract, complete event-family/consumer acceptance, AV-SCEN-07 and the Yavuz-owned WP-NORMAL broker recovery run remain open. `repo:ci/integration/test_core_outbox_twin.py` `repo:services/manufacturing-core/tests/persistence/test_transitions_persistence.py` `repo:packages/contracts/registry/core.lot-dispatch-authorized.v1.json` `run:RUN-CORE-005-CURRENT-MAIN-0DE38FD-20261208` |
| DOD-WP-06 | PASS | Core retains health, correlation-aware structured outcomes and outbox publication-delay instrumentation. The latency metric is instrumentation only; NFR-PERF-003 benchmark acceptance is not claimed. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/src/manufacturing_core/outbox_publisher.py` `repo:tools/demo-runtime/src/cap_demo_runtime/relay.py` |
| DOD-WP-12 | PASS | Database and event assertions are disposable engineering acceptance, not real-factory observations, milestone evidence or final research results. `repo:evidence/WP-CORE-005/RUN-CORE-005-CURRENT-MAIN-0DE38FD-20261208.json` |

## Remaining acceptance

The current-main validation passed two focused real PostgreSQL 18/NATS JetStream
integration tests and five real PostgreSQL Core persistence tests. The release-event
contract gap and dispatch consumer/full event-family acceptance remain unresolved.
The separate five-minute WP-NORMAL broker interruption scenario is owned by Yavuz
and was not run as part of this Core-local validation. No event semantics, consumer
binding, NFR pass or lifecycle transition is inferred here.

## Documentation provenance boundary

The current WBS paragraph describing the Twin test database role and dispatch
scenario is stale relative to the current-main test code and this run. The approved
`project_control/merged_external_bindings.yaml` policy pins the whole WBS source hash
`32870c04f023ec6cb526881aa3d4d2a6df88965743c25ecdb7029c2b0ceff4a2`. Editing the
WBS here makes the generated merged-binding provenance check fail. This WP branch
leaves the WBS unchanged; correcting it requires a separately approved control item
that refreshes the pinned provenance.
