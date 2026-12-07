# WP-TWIN-002 current-main validation — 2026-12-07

- Repository current main when refreshed: `66272f5c5474afd9bf809a1606bc2e9d43ad2997`.
- Full REAL integration acceptance ran at exact main `02594bda79ba2714f5729ecaddfe08821e520336` in CI run [47843208200](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47843208200).
- The only changes from `02594bd` to current main `66272f5` are the two WP-CICD-003 post-merge evidence files; Twin implementation, tests, contracts and runtime configuration are unchanged.
- Current-main CI, projectctl regression and release validation also succeeded at `66272f5` in runs [47844558218](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47844558218), [47844558406](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47844558406) and [47844558405](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47844558405). The `66272f5` CI integration job was skipped by changed-scope filtering; the exact-source integration evidence is the successful `02594bd` run above.

## Exact-source REAL integration and UI acceptance

- `ci/integration -m integration`: **5 passed in 4.09 seconds**, including `ci/integration/test_twin_broker_recovery.py` and its real JetStream interruption/recovery test.
- Core outbox to durable Twin projection over real PostgreSQL and JetStream: **2 passed**.
- Twin persistent PostgreSQL projection integration: **6 passed**.
- The real Core/Twin demo scenario ran with `CAP_DEMO_STALE_INTEGRATION=1`; its verification reported `OVERALL PASS`, including the stale Twin presentation checks.
- The same CI run's required static, unit, contract, integration and CI-gate jobs succeeded.
- `mfgctl trace validate` and `mfgctl trace drift --strict` both pass on current main `66272f5` after this evidence binding is seeded.

## Acceptance boundary

This evidence records WP-scoped real interruption/recovery and stale-state presentation. The recovery test restarts a disposable broker and verifies degraded freshness until backlog drain; it does not hold the broker down for five minutes. Therefore it does **not** claim the `RES-BROKER-001` five-minute interruption / at-most-15-minute drain target or full AV-SCEN-07 acceptance. AV-SCEN-01/09, BENCH-PERF-CORE, final evaluation and DEP-035 milestone readiness remain open. Requirement evidence states stay `EVIDENCE_PENDING`; generated test payloads are not factory observations.

The focused local pytest invocation attempted during this refresh stopped at test collection because its shell omitted the CI source paths (`manufacturing_core` was not importable). It did not execute the test. The successful exact-main CI run above used the canonical integration `PYTHONPATH` and executed the test.
