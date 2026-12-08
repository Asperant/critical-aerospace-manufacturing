# WP-TWIN-002 current-main verification — 2026-12-08

Owner: Asrın Dündar. Exact current main: `6d2bdba81a383ad31eae38279942e3b568ee5701`. Technical verification closure: PR #295, merge `501b424605a37ddc20765484c54c9045e8a030b1`. This is a WP-scoped evidence refresh; runtime behavior and canonical trace semantics did not change.

## Current-main CI

- `ci`: run 47983311950 — SUCCESS at `6d2bdba81a383ad31eae38279942e3b568ee5701`. T1 unit, static and contract passed; T1 integration was skipped by scope; `ci-gate` passed.
- `projectctl-full-regression`: run 47983311901 — SUCCESS at `6d2bdba81a383ad31eae38279942e3b568ee5701`.
- `release`: run 47983312038 — SUCCESS at `6d2bdba81a383ad31eae38279942e3b568ee5701`.
- `cap_trace validate --json`: PASS, 12 checks and zero findings.
- `cap_trace drift --strict`: PASS, no drift.

## Real WP acceptance reused

The latest relevant REAL integration is CI run [47931178957](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47931178957), job 147019791420, on source main `4f56e3202eb0f8614f7d09ac852b38df3ec1458f`. It passed real PostgreSQL Twin persistence, Core outbox-to-Twin projection, JetStream interruption/backlog recovery and authenticated stale-state browser acceptance. Exact-revision comparison from `4f56e3202eb0f8614f7d09ac852b38df3ec1458f` to `6d2bdba81a383ad31eae38279942e3b568ee5701` found no changes in the four scoped Twin runtime/test/browser paths to `services/operational-twin/**`, `ci/integration/test_twin_broker_recovery.py`, `ci/integration/test_core_outbox_twin.py`, or `services/command-center-web/e2e/demo-runtime.spec.ts`.

This evidence covers the bounded WP contribution for epistemic classes, freshness, sequence-gap degradation, delayed ACK/redelivery, backlog drain and stale UI semantics. It does not claim the broader AV-SCEN-07 five-minute outage / 15-minute drain target, AV-SCEN-01/09, BENCH-PERF-CORE or EV-L4/final evaluation. `DEP-035` remains at its later-stage gate. Generated test payloads are not factory observations.

Run record: `evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-6D2BDBA-20261208.json`.
