# WP-TWIN-002 current-main verification — 2026-12-08

Owner: Asrın Dündar. Exact current main: `46eed3007f7839f4f3a3cb23f392f8ea731f5e3b`. Technical verification closure: PR #295, merge `501b424605a37ddc20765484c54c9045e8a030b1`. This is a WP-scoped evidence refresh; runtime behavior and canonical trace semantics did not change.

## Current-main CI

- `ci`: run 47979769383 — SUCCESS at `46eed3007f7839f4f3a3cb23f392f8ea731f5e3b`. T1 unit, static and contract passed; T1 integration was skipped by scope; `ci-gate` passed.
- `projectctl-full-regression`: run 47979769317 — SUCCESS at `46eed3007f7839f4f3a3cb23f392f8ea731f5e3b`.
- `release`: run 47979769327 — SUCCESS at `46eed3007f7839f4f3a3cb23f392f8ea731f5e3b`.
- `cap_trace validate --json`: PASS, 12 checks and zero findings.
- `cap_trace drift --strict`: PASS, no drift.

## Real WP acceptance reused

The latest relevant REAL integration is CI run [47931178957](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47931178957), job 147019791420, on source main `4f56e3202eb0f8614f7d09ac852b38df3ec1458f`. It passed real PostgreSQL Twin persistence, Core outbox-to-Twin projection, JetStream interruption/backlog recovery and authenticated stale-state browser acceptance. GitHub's commit comparison confirms no changes through `46eed3007f7839f4f3a3cb23f392f8ea731f5e3b` to `services/operational-twin/**`, `ci/integration/test_twin_broker_recovery.py`, `ci/integration/test_core_outbox_twin.py`, or `services/command-center-web/e2e/demo-runtime.spec.ts`.

This evidence covers the bounded WP contribution for epistemic classes, freshness, sequence-gap degradation, delayed ACK/redelivery, backlog drain and stale UI semantics. It does not claim the broader AV-SCEN-07 five-minute outage / 15-minute drain target, AV-SCEN-01/09, BENCH-PERF-CORE or EV-L4/final evaluation. `DEP-035` remains at its later-stage gate. Generated test payloads are not factory observations.

Run record: `evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-46EED30-20261208.json`.
