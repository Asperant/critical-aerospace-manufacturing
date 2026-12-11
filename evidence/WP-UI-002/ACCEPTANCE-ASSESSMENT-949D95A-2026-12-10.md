# WP-UI-002 post-merge acceptance assessment — 2026-12-10

Source main: `949d95a2b500a64ad3718dfe119fe521f6485bc4`.
Corrective implementation: PR #372, merged at `bd14cfc64976677b0b14c540b2aad466bcf9b214`.
Trace reconciliation: PR #417, merged at the source main above.
Requirements: `FR-UI-002`, `NFR-PERF-005`.

## Selected DoD

| Criterion | Assessment | Basis |
|---|---|---|
| DOD-WP-01 | PENDING | UI, BFF and demo state views exist, but current Twin projections lack required lot lifecycle/execution/hold/route-position and equipment maintenance facts. The real browser request returned 503. |
| DOD-WP-02 | PASS | PR #417 records concrete implementation references and the failed integration run; coverage is IMPLEMENTED, evidence EVIDENCE_PENDING, and no EVIDENCED_BY or acceptance claim was added. Main trace validation and strict drift pass. |
| DOD-WP-03 | PASS | Exact-main `ci` (48557024238), `projectctl-full-regression` (48557024421) and `release` (48557024429) all succeeded at this source main. |
| DOD-WP-04 | PASS | Existing BFF, demo-reader and browser tests cover malformed, unavailable, wrong-world and partial-state failures. The current integration observation also confirms partial Twin state fails closed with HTTP 503. |
| DOD-WP-06 | PENDING | The bounded polling and correlation-aware request surfaces exist, but the required accepted-profile state-visibility latency measurement/metric for NFR-PERF-005 has not been executed. |
| DOD-WP-07 | PASS | The WP closeout and this acceptance note document operator-visible behavior, limitations and continuation requirements. |
| DOD-WP-12 | PASS | Synthetic fixtures are limited to deterministic local tests; no fixture is claimed as integrated or milestone evidence. |

## Acceptance boundary

The integration observation at source main `e1f1d86e7d4641e091889d1fc09d4200bde2c1ec`
ran CI job 48081664562 against byte-identical UI, BFF and demo-runtime source and
failed `GET /v1/facility-state?world_id=DEMO-WORLD` with HTTP 503. It is a real
failure record, not a pass. `AV-SCEN-01` and `DEMO-GS01-001` remain unexecuted.

The canonical event-backed Twin projection does not provide all fields required
by `bff.facility-state.v1`; adding fields or defaults without an approved
producer/contract path would change semantics. The accepted-profile p95
measurement is also unexecuted. `DOD-WP-08` applicability remains ambiguous:
the WP card omits it while the general DoD says it applies to S2 NFR-driven WPs.
No DONE or lifecycle transition is claimed.
