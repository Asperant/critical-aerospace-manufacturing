# WP-TWIN-001 current-main technical DoD assessment — 2026-12-08

Scope: selected WP-TWIN-001 DoD only. Technical closure remains PR #333 / `6925609448e5e153d65115a1dd3d1eab448f6348`. Exact source main: `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a`. This assessment does not claim broader AV scenarios, milestone readiness or final research acceptance.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Deterministic event projector, EVT-002/EVT-003 consumer, PostgreSQL projection and source-revision ledger are present. Exact-main current source and REAL integration passed. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/nats_consumer.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:services/operational-twin/migrations/0001_twin.sql` `pr:333` |
| DOD-WP-02 | PASS | Trace registry validation and strict drift pass after binding WP-owned records to exact source main; evidence status is unchanged. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Current-main `ci` 48018765665, `projectctl-full-regression` 48018766125 and `release` 48018765792 succeeded at the exact revision. |
| DOD-WP-05 | PASS | Exact-main REAL integration passed two Core outbox-to-Twin tests, eight PostgreSQL Twin projection tests, and five integration smoke tests (including broker recovery). `repo:ci/integration/test_core_outbox_twin.py` `repo:services/operational-twin/tests/test_postgres_projection.py` |
| DOD-WP-06 | PASS | Projection health exposes freshness, world/branch scope, applied-event count, source revision and degraded reason; current-main projection and broker-recovery checks passed. `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/tests/test_postgres_projection.py` |
| DOD-WP-12 | PASS | CI used disposable databases, brokers and generated payloads. No factory or production-performance claim. `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-FF736D0-20261208.json` |

## Acceptance boundary

EV-L5, formal AV-SCEN-01/E2E-01, deployed identity acceptance and broader integration readiness remain pending at their existing gates. These limits are not promoted by this selected-DoD assessment.
