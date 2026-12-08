# WP-EVT-002 current-main acceptance assessment — 2026-12-08

Source main: `2984906c2b84d38690b32fabe5d7ddb3311f1575`.
Technical envelope PR: #238, merge `bb6337519b76828a8b3b1621470ae0a6b4b3c955`.
The real Core/NATS/Twin implementation is shared with WP-CORE-005 PR #247; this
assessment cites that executable integration path without transferring its
implementation ownership. Current run: `RUN-EVT-002-CURRENT-MAIN-2984906-20261208`.

| DoD | Result | Evidence and boundary |
|---|---|---|
| DOD-WP-01 | PENDING | Typed envelope and NATS propagation are present. HTTP transport context and Temporal propagation remain unimplemented: CHG-035 defines no HTTP route/wire/auth contract, and Temporal adapter ownership is WP-AUTO-001 / Batuhan. |
| DOD-WP-02 | PASS for this scoped evidence update | RTM trace links point to the exact current-main run/bundle while FR-EVT-002/003/004 and NFR-DATA-008 remain EVIDENCE_PENDING. Trace validation and strict drift passed. |
| DOD-WP-03 | PASS | Exact-main `ci`, `projectctl-full-regression`, and `release` runs all succeeded. Main `t1-integration` was skipped by scope; a separate disposable PostgreSQL/JetStream integration run passed. |
| DOD-WP-04 | PASS for exercised paths | Envelope tests and real broker tests cover malformed/invalid envelope behavior, retry after ACK, same-world persistence, and cross-world rejection without ledger/projection mutation. Other transports and broader AV scenarios remain untested. |
| DOD-WP-06 | PENDING | Current NATS path preserves envelope identifiers/context. `TEST-OBS-TRACEPROP`, broader runtime propagation and persisted formal-time acceptance remain outstanding; the latter is owned by the NFR-DATA-008 owner. |
| DOD-WP-07 | PENDING | HTTP and Temporal runtime operation paths are unavailable, so their applicable operator runbooks and operational guidance cannot be accepted. |
| DOD-WP-12 | PASS | Fixtures and synthetic test data are limited to software verification; no production or factory behavior is claimed. |

## Exact remaining work

- **HTTP / BIND-EVT002-HTTP-BFF:** define and approve the Core route, request/wire
  context schema, service authentication and BFF client mapping before transport
  implementation. CHG-035 explicitly adds none of these details. WP-UI-001 owns
  the BFF client; WP-CORE-001 owns Core ingress; WP-EVT-002 owns shared
  propagation integration.
- **Temporal / BIND-EVT002-TEMPORAL:** WP-AUTO-001 / Batuhan must supply the
  replay-safe workflow/activity/worker context contract and hooks before
  integration can be implemented.
- **Trace/time acceptance:** `TEST-OBS-TRACEPROP`, persisted formal UTC versus
  simulation-time evidence and the associated zero-ambiguity measurement remain
  open; the NFR-DATA-008 owner is Yavuz.
- **Integrated scenarios and operations:** broader downstream adoption and
  AV-SCEN-01/09/10 remain unexecuted; the unavailable HTTP/Temporal interfaces
  prevent their full connected-path acceptance.

All currently executable Asrın envelope and NATS work is implemented and tested.
No full WP acceptance, global DN-EVT-CONTRACTS readiness, or DONE claim is made.
