# WP-TWIN-001 current-main validation — 2026-12-08

Assessed source main: `1fc4b5f5ca568b57cc3f1ae4b08f660da8b87f9e`.

The exact-main GitHub Actions `ci`, `projectctl-full-regression`, and `release` runs succeeded. The exact-main `t1-unit` job succeeded. The `t1-integration` job was skipped by the changed-scope gate; no integration execution at this SHA is claimed.

The last REAL integration run was `48018765665` at `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a`. It passed the integration smoke suite, Core outbox-to-durable-Twin projection, and Twin PostgreSQL projection on disposable PostgreSQL 18 and NATS JetStream. `services/operational-twin/src/operational_twin`, `services/operational-twin/tests`, `ci/integration/test_core_outbox_twin.py`, and `ci/integration/test_twin_broker_recovery.py` are byte-identical between that integration SHA and assessed main.

This is WP-selected technical evidence only. It does not claim factory data, production performance, formal AV-SCEN-01/E2E-01 acceptance, deployed service-identity acceptance, broader integration readiness, or Plane lifecycle completion. The following evidence-only PR and its post-merge main CI are assessed separately at their exact revisions.
