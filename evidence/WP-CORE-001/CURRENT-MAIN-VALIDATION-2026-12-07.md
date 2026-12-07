# WP-CORE-001 current-main validation — 2026-12-07

Owner: Asrın Dündar. Current main: `3ef4fb9f3be1b431803d91fe1fbb2cf352c3be6f`. Core boundary implementation: PR #264, merge `a5d1919efa1fc07baa9abee48e87ed9852f48d76`. Current-main reconciliation metadata: PR #289, merge `3ef4fb9f3be1b431803d91fe1fbb2cf352c3be6f`.

Requirements: FR-CORE-001, FR-CORE-002, FR-CORE-013.

## Test execution

The current-main Core suite was run at source revision `017c88d66e4243f48f5b5f8ae5ce627ca35c5c15` using the locked CI Python environment and a disposable PostgreSQL 18.6 container bound to loopback. The repository source and tests in `services/manufacturing-core` and `packages/contracts` have no changes between that source revision and current main `3ef4fb9f3be1b431803d91fe1fbb2cf352c3be6f`.

- Core non-integration suite: **438 passed, 118 deselected in 1.89 seconds**.
- Full Core PostgreSQL persistence integration suite: **118 passed in 31.25 seconds**.
- PostgreSQL image: `postgres:18.6-alpine`, digest `postgres@sha256:9ba53c7d41ea093baf5c1ba635ba5434c4f979880527d49bb7d9237d3193085b`.
- Run record: `evidence/WP-CORE-001/RUN-CORE-001-CURRENT-MAIN-20261207.json`.

The suites exercise the Core domain and query boundary, normal and re-entrant query paths, persistence, migration/replay, and restricted PostgreSQL roles. They do not establish deployed service identities or the complete `TEST-SEC-SVCID` integration acceptance.

## Exact-current-main CI

All required workflows succeeded at `3ef4fb9f3be1b431803d91fe1fbb2cf352c3be6f`:

- CI: [47763905732](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47763905732)
- projectctl-full-regression: [47763905824](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47763905824)
- release: [47763905879](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47763905879)

## Acceptance boundary

PR #264 implements the Core internal versioned context boundary for `core.order-query` v1. It checks the explicit request WorldID against the server-derived trusted context, carries correlation/causation/trace and typed UTC-versus-simulation time, and invokes the existing read-only Core query. It does not add raw HTTP authentication or a route. No Operations BFF-to-Core exchange, no WP-EVT-002 integrated propagation, no no-fixture F0 AV-SCEN/E2E path, and no EV-L5 acceptance are evidenced here. Those remain pending at their owning consumer/integration boundaries. No live-factory behavior is claimed.

The disposable database and test fixtures are integration infrastructure only; their data is not represented as real manufacturing data.
