# WP-TWIN-001 selected DoD assessment — 2026-12-08

Accountable owner: Asrın Dündar. Technical closure remains PR #333, merge SHA `6925609448e5e153d65115a1dd3d1eab448f6348`. This assessment is bound to exact current main `db12084c8ae15995b246ca09dc12c19aa6b7c3b8`.

| Criterion | Result | Evidence and boundary |
|---|---|---|
| DOD-WP-01 | PASS | Deterministic event projector, EVT-002/EVT-003 consumer, PostgreSQL projection and source-revision ledger are present. The current source also imports the additive WP-TWIN-006 effect query; exact-main unit and REAL integration jobs passed. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/nats_consumer.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:services/operational-twin/migrations/0001_twin.sql` `pr:333` |
| DOD-WP-02 | PASS | FR-TWIN-001/002/009 trace edges bind the current run and bundle. Trace validation, strict drift and generated evidence coverage pass; requirement evidence states are unchanged. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | `ci` 48012406131, `projectctl-full-regression` 48012405885 and `release` 48012405761 succeeded on exact `db12084`. |
| DOD-WP-05 | PASS | Exact-main REAL integration passed: two Core outbox → JetStream → Twin tests and six Twin PostgreSQL projection tests. `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-DB12084-20261208.json` `repo:ci/integration/test_core_outbox_twin.py` |
| DOD-WP-06 | PASS | Projection health exposes freshness, world/branch scope, applied-event count, source revision and degraded reason; current-main projection and broker-recovery tests passed. `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/tests/test_postgres_projection.py` |
| DOD-WP-12 | PASS | CI used disposable databases, brokers and generated payloads. No fixture data is presented as real manufacturing output or research evaluation. `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-DB12084-20261208.json` |

## Remaining acceptance

EV-L5, formal AV-SCEN-01/E2E-01, deployed identity acceptance and wider integration readiness remain pending at their existing gates. This selected DoD assessment does not promote them.
