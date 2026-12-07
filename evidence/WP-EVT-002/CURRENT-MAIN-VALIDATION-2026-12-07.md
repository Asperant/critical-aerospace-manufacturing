# WP-EVT-002 current-main validation — 2026-12-07

Owner scope: Asrın Dündar. Tested source main: fa1115f26da69db0b2a0da1ff479dcea1d964647.

## Executed verification

- Contract envelope and WorldID suite: 181 passed in 0.67s using the pinned CI Python environment.
- Real Core outbox → JetStream → durable Twin integration: 2 passed in 4.05s against disposable loopback PostgreSQL 18.6 and NATS JetStream 2.10.22. One path covered accepted PlaceLotOnHold and one covered accepted DispatchLot publication. The tests exercise a simulated relay crash after broker ACK, retry/deduplication, durable receipt and Twin projection; envelope metadata is checked at the consumer.
- PostgreSQL and NATS images were recorded by digest in the run record. Services bound only to loopback with a unique prefix and non-shared ports; containers and test-created database roles were removed after the run.
- Trace validation: PASS, TL-01..12, zero findings. Strict RTM/trace drift: PASS.
- projectctl validation: PASS (offline source consistency only).
- Exact-source-main CI: ci 47815615408, projectctl-full-regression 47815615406 and release 47815615571 all succeeded on the tested SHA.
- Both reviewed EVT-002 consumer-scope digests (HTTP-BFF and TEMPORAL) were mechanically refreshed to a21fd6544fcc82c977fb04d336da242b8c896b18182269e7f2e8c2744417c615 from this WP's canonical WBS/RTM projection under CHG-023. Binding identities, requirements and producer output paths are unchanged.

## Scope and remaining acceptance

The test run verifies the current envelope/schema and the available Core/NATS/Twin propagation slice. It does not make synthetic fixtures into production bindings.

services/operations-bff/src/operations_bff/backend_context.py is absent. Current Core exposes no HTTP route/wire operation for this adapter, and CHG-035 explicitly does not add route or payload semantics. Implementing HTTP propagation here would invent the missing binding. The BIND-EVT002-TEMPORAL output is assigned to WP-AUTO-001 / Batuhan and its workflow/activity context hooks are absent.

A real broker-path mismatched-WorldID rejection, TEST-OBS-TRACEPROP, persisted formal time evidence, broader consumer adoption and AV-SCEN-01/09/10 were not run. No full WP acceptance, readiness promotion or DONE claim is made. projectctl check-done remains UNKNOWN for the selected DoD gaps.
