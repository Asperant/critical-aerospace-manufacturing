# WP-TWIN-001 current-main acceptance — 2026-12-07

Owner: Asrın Dündar. Current main: `001ab5737d76fb70495af9c1de4c7dc90f36f867`. Recent projection coverage PRs: #254, #266 and #269; latest Twin projection test/code closure merge: `eb1319f8753ea4ff829557d7f4e9df4abd3892ba`. Evidence is refreshed at exact current main `001ab5737d76fb70495af9c1de4c7dc90f36f867`.

Requirements: FR-TWIN-001, FR-TWIN-002, FR-TWIN-009.

## Focused verification

- Operational Twin non-integration tests: **23 passed, 6 integration tests deselected in 0.64 seconds**.
- Real PostgreSQL projection, ledger, restart, sequence-gap, catch-up and recovery tests: **6 passed in 3.13 seconds**.
- Real Core outbox → NATS JetStream → durable Twin projection integration: **1 passed in 7.80 seconds**. The path used disposable PostgreSQL 18.6 and NATS JetStream 2.10.22 bound to loopback only. It exercised two accepted Core `LotHeld` events, restricted Core/Twin database runtime roles, durable projection state, source EventID/revision, `WorldID`/`PRIMARY` branch scope, envelope context preservation, lag degradation and recovery.
- Run record: `evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-20261207.json`.

## Exact-current-main CI

All required workflows succeeded at `001ab5737d76fb70495af9c1de4c7dc90f36f867`:

- CI: [47767380174](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47767380174)
- projectctl-full-regression: [47767380224](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47767380224)
- release: [47767380034](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47767380034)

## Acceptance boundary

The current-main evidence verifies the real Core/PostgreSQL outbox → NATS JetStream → EVT-003 consumer → PostgreSQL Twin projection path, the event-derived production/equipment/quality projector behavior exercised by CI, no direct canonical-state mutation surface, and source EventID/revision persistence. The tests use disposable generated data and do not claim real-factory observations, deployed service identities, the formal AV-SCEN-01/E2E-01 evaluation path, EV-L5 evaluation, or global DN-EVT-SPINE/DN-RT-PG readiness. FR-TWIN-001 therefore remains `EVIDENCE_PENDING`; its F0 evaluation target is not promoted. FR-TWIN-002 and FR-TWIN-009 meet their recorded EV-L2 test targets on current main.

The integration infrastructure is real disposable infrastructure. Test payloads are generated acceptance inputs, not factory data.
