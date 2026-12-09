# WP-TWIN-001 current-main acceptance — 2026-12-08

Owner: Asrın Dündar. Current main: 9a4a2340ed0ca72db31176bdf6bb1b6394c08679. Technical correction merged in PR #333 at 6925609448e5e153d65115a1dd3d1eab448f6348; PR #335 corrected the WP-TWIN-002 browser acceptance that had made the earlier post-merge CI fail.

Requirements: FR-TWIN-001, FR-TWIN-002, FR-TWIN-009.

## Focused verification

- Operational Twin non-integration tests: **27 passed; 6 integration tests deselected**.
- Real PostgreSQL 18 projection, ledger, restart, sequence-gap, catch-up and recovery tests: **6 passed**.
- Real Core outbox → NATS JetStream → durable Twin projection integration: **1 passed** at code revision 464cd13; the selected source and test files are unchanged at current main 9a4a234. The path used disposable loopback PostgreSQL 18 and NATS JetStream; it exercised accepted Core LotHeld events, separate hold/lifecycle/execution fields, source EventID/revision, world/branch admission, durable projection state, envelope context, lag degradation and recovery.
- Trace validation: **PASS, zero findings** on the evidence-refresh branch after binding canonical §17 rows, the seeded registry and generated views to this run and bundle; PR CI repeats the validation.
- Run record: evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-9A4A234-20261208.json.

## Exact-current-main CI

All three required workflows succeeded at exact current main 9a4a2340ed0ca72db31176bdf6bb1b6394c08679:

- CI: [47923151930](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47923151930)
- projectctl-full-regression: [47923152206](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47923152206)
- release: [47923151932](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47923151932)

## Acceptance boundary

Exact-main CI at 9a4a234 and the supporting real integration at 464cd13 verify the Core/PostgreSQL outbox → NATS JetStream → EVT-003 consumer → PostgreSQL Twin projection path and Twin persistence/restart/catch-up tests. The selected implementation, contract and test paths are unchanged between those revisions. The tests use disposable generated data and do not claim real-factory observations, deployed service identities, formal AV-SCEN-01/E2E-01 acceptance, EV-L5 evaluation, or global DN-EVT-SPINE/DN-RT-PG readiness. FR-TWIN-001 therefore remains EVIDENCE_PENDING; FR-TWIN-002 and FR-TWIN-009 retain their recorded EV-L2 test dispositions.

The integration infrastructure is real disposable infrastructure. Test payloads are generated acceptance inputs, not factory data.
