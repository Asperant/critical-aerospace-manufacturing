# WP-EVT-002 current-main validation — 2026-12-08

Source main: `2984906c2b84d38690b32fabe5d7ddb3311f1575`. Run:
`RUN-EVT-002-CURRENT-MAIN-2984906-20261208`.

## Executed on exact current main

- Envelope suite: **181 passed** (`ci/tests/test_event_envelope.py`, 0.66 s).
- Real Core/outbox/JetStream/Twin suite: **2 passed** (`ci/integration/test_core_outbox_twin.py`, 9.90 s) using isolated loopback PostgreSQL 18.6 and JetStream 2.10.22 containers. The run covers `PlaceLotOnHold` and `DispatchLot` publication, retry after a simulated crash following JetStream ACK, durable Twin projection, context preservation, and a real broker delivery with a valid envelope scoped to the wrong WorldID. The consumer rejects that delivery; the processed-message ledger and projection remain unchanged.
- The first integration invocation ended in fixture setup while PostgreSQL was replacing its init server with the final server. Both tests failed to connect before their test bodies ran. Container logs and `pg_isready` confirmed the transient startup window; the same command was run once after readiness and passed. No test or product code changed between attempts.
- Exact-main GitHub Actions: `ci` 48068711945, `projectctl-full-regression` 48068711630, and `release` 48068711500 succeeded on this SHA. `ci` skipped `t1-integration` by scope; the isolated integration run above supplies the actual broker/database result.
- `mfgctl trace validate --json --base origin/main`: PASS, zero findings; `mfgctl trace drift --strict`: PASS.

## Binding and acceptance boundary

The envelope library, typed schema/time model, Core publisher, and Twin consumer
are present. The current BFF has PR #310's typed session-derived context binder,
but no approved Core HTTP route, context wire schema, or service-auth mapping;
the actual HTTP backend client binding remains unavailable under CHG-035. The
Temporal workflow/activity adapter remains a WP-AUTO-001 output owned by Batuhan
and is not present. The NATS run is real integration evidence for the exercised
Core/Twin path, not blanket propagation acceptance.

Remaining evidence includes `TEST-OBS-TRACEPROP`, persisted formal-time
validation for NFR-DATA-008, broader consumer propagation, AV-SCEN-01/09/10 and
the HTTP/Temporal paths. Requirement evidence remains `EVIDENCE_PENDING`; no
readiness, DONE, factory or production claim is made.

Campaign outcome: `OWNER_WORK_COMPLETE_EXTERNAL_ACCEPTANCE_PENDING` for currently
executable Asrın work. The exact unresolved interfaces and owners are recorded in
`ACCEPTANCE-ASSESSMENT-2026-12-08.md`.
