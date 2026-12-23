# WP-CORE-005 selected DoD assessment — exact main 4e484ad — 2026-12-19

## Binding

- WP: `WP-CORE-005`
- Dispatch-to-Twin implementation: PR #384, merged as `80792ec1d702d2e170ad1f0c9e2ae25e8d47f6cb`
- Material hold release event: PR #426, merged as `a93cb0818c1f8efb0621412d8a8cba518d100f05`
- Exact tested main: `4e484ad1bfd74eaeff947d536314b863f366dd9b`
- Exact-main CI: `ci` 50430172709, `projectctl-full-regression` 50430172725 and `release` 50430172717 — all succeeded.
- Real integration job: `ci` job 155601476754 passed against disposable PostgreSQL 18, JetStream and the durable Twin projection.

## Selected DoD

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Accepted hold, release and dispatch domain events use the transactional Core outbox; schemas and the durable Twin consumer/projection are present. `repo:services/manufacturing-core/src/manufacturing_core/outbox_publisher.py` `repo:services/manufacturing-core/src/manufacturing_core/transitions.py` `repo:services/operational-twin/src/operational_twin/nats_consumer.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `pr:384` `pr:426` |
| DOD-WP-02 | PASS | FR-CORE-014/015 trace remains bound without promoting evidence status beyond what the tests establish. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required exact-main CI, full projectctl regression and release all succeeded at `4e484ad`. `run:50430172709` `run:50430172725` `run:50430172717` |
| DOD-WP-05 | PASS | Real infrastructure acceptance covers Core PostgreSQL transaction/outbox, JetStream delivery and retry/duplicate handling, hold/release and dispatch event projection, Twin durable PostgreSQL state, and projection restart/revision behavior. The integration path uses real services, not mocked DB/broker. `repo:ci/integration/test_core_outbox_twin.py` `repo:services/operational-twin/tests/test_postgres_projection.py` `run:50430172709` |
| DOD-WP-06 | PASS | Correlation-aware structured outcomes, health and outbox publication-delay instrumentation are present; no latency threshold is claimed. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/src/manufacturing_core/outbox_publisher.py` |
| DOD-WP-12 | PASS | Acceptance uses disposable infrastructure and synthetic engineering events; no factory data or production performance is claimed. `repo:evidence/WP-CORE-005/RUN-CORE-005-POST-OUTBOX-TWIN-20261219.json` |

## Remaining acceptance boundary

This verifies the WP-CORE-005 Core → JetStream → durable Twin behavior added by existing PRs #384 and #426. It does not claim AV-SCEN-01, AV-SCEN-07, NFR-PERF-003, or the separate WP-NORMAL broker interruption/recovery run owned by Yavuz. No runtime production deployment or broader event-family coverage is inferred.
