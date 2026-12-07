# WP-TWIN-001 current-main acceptance — 2026-12-07

Owner: Asrın Dündar. Current main: `fc09dda1b3c3ba319c035e72b863267e35301a9a`. Projection implementation remains in merged PRs #254, #266 and #269; this refresh records acceptance for the changed shared integration test and rebinds current trace evidence.

Requirements: FR-TWIN-001, FR-TWIN-002, FR-TWIN-009.

## Focused verification

- Operational Twin non-integration tests: **23 passed, 6 integration tests deselected in 0.63 seconds**.
- Real PostgreSQL 18 projection, ledger, restart, sequence-gap, catch-up and recovery tests: **6 passed in 2.78 seconds**.
- Real Core outbox → NATS JetStream → durable Twin projection integration: **1 passed in 3.17 seconds**. The path used disposable loopback PostgreSQL 18 and NATS JetStream 2.10.22. It exercised accepted Core `LotHeld` events, restricted Core/Twin database runtime roles, durable projection state, source EventID/revision, `WorldID`/`PRIMARY` branch scope, envelope context preservation, lag degradation and recovery.
- Run record: `evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-FC09-20261207.json`.

## Exact-current-main CI

All required workflows succeeded at `fc09dda1b3c3ba319c035e72b863267e35301a9a`:

- CI: [47801297297](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47801297297)
- projectctl-full-regression: [47801297151](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47801297151)
- release: [47801297290](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47801297290)

## Acceptance boundary

The current-main evidence verifies the real Core/PostgreSQL outbox → NATS JetStream → EVT-003 consumer → PostgreSQL Twin projection path and the projection persistence/restart/catch-up tests. The tests use disposable generated data and do not claim real-factory observations, deployed service identities, the formal AV-SCEN-01/E2E-01 evaluation path, EV-L5 evaluation, or global DN-EVT-SPINE/DN-RT-PG readiness. FR-TWIN-001 therefore remains `EVIDENCE_PENDING`; its F0 evaluation target is not promoted. FR-TWIN-002 and FR-TWIN-009 retain their recorded EV-L2 test dispositions.

The integration infrastructure is real disposable infrastructure. Test payloads are generated acceptance inputs, not factory data.
