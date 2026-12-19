# WP-CORE-005 dispatch-to-Twin consumer integration

Date: 2026-12-08. Work branch: `wp/WP-CORE-005-dispatch-twin-consumer`.
Base current main: `9a7a83f13c584e8c45e9c826f21dd0820ff7e733`.
Tested implementation revision: `90d4a9853f02764ca1cb33afb41e1a99b54e2833`.
Requirements in this test's scope: `FR-CORE-014`, `FR-CORE-015`.

## Result

The complete focused integration module passed: **2 passed**. This includes the
new `test_real_core_dispatch_outbox_to_durable_twin_projection` path and the
existing hold/outbox/Twin projection path.

The dispatch test executes `DispatchLot` through the restricted Core runtime
role, publishes its persisted outbox event to a disposable real JetStream stream,
and delivers it through `operational_twin.nats_consumer.build_consumer` using a
restricted Twin runtime role. It asserts the durable Twin event ledger, source
event and aggregate revision, dispatch identity, `dispatchable` projection,
fresh projection status, and acknowledged JetStream delivery.

## Environment and checks

- PostgreSQL `postgres:18-alpine`, image digest
  `sha256:898c60cb390d1085bc97bdd6a1ae968757421df394b071848b52b1c09c89d6a5`.
- NATS JetStream `nats:2.10.22-alpine`, image digest
  `sha256:73b0ba5fec5518c5f698597c58d2a3350a2b5ccae43e84c308f8d2da1242deca`.
- CI integration service ports were isolated on loopback (`55473`, `54273`,
  `58273`). The service script's 60-second PostgreSQL readiness window expired
  during first initialization; the same container subsequently reached
  `pg_isready` acceptance. The focused test and then the full module passed;
  no failing test was rerun.
- Command: `uv run --project ci --locked python -m pytest
  ci/integration/test_core_outbox_twin.py -m integration -q`, with the CI
  integration `PYTHONPATH`, disposable PostgreSQL DSN and JetStream URL.
- `ci/scripts/static_ratchet.py check`: PASS; no new findings.
- `ci/scripts/check_test_strategy.py`: PASS; 224 test files across 82 suites,
  zero violations.
- `mfgctl trace validate --json`: PASS, zero findings.
- `mfgctl trace drift --strict`: PASS, no drift.
- `git diff --check`: PASS.

The disposable database, generated roles and per-test stream/durable were
removed. The isolated PostgreSQL and NATS containers were stopped and removed.

## Acceptance boundary

This proves the dispatch event can pass through the existing Twin consumer
adapter and projection in a test-only real infrastructure path. The stream and
subject are generated for the test; this does not assert a deployed production
subject/durable registration, a production broker ACL, AV-SCEN-07, or the
Yavuz-owned WP-NORMAL broker recovery acceptance. Since PR #426 merged the
canonical `production.material-hold-released` outbox event and its test path,
this suite now covers both hold-release and dispatch projections. WP-CORE-005
still requires the latest PR CI and exact post-merge acceptance; no DONE claim
is made.

This run is on the implementation branch. Required PR CI and exact post-merge
main validation remain pending.
