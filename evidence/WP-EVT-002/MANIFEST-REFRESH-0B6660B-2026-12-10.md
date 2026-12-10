# WP-EVT-002 EvidenceBundle integrity refresh — 2026-12-10

Current main at refresh: `0b6660be09d115c56674fe8bbceee0f01d8c4ad1`.
The EvidenceBundle's original run remains
`RUN-EVT-002-CURRENT-MAIN-2984906-20261208`, executed against source main
`2984906c2b84d38690b32fabe5d7ddb3311f1575`. Its test results, source revision,
environment and claim boundary are unchanged.

The RTM and generated trace files changed in unrelated WP-scoped trace
reconciliations. This refresh rebinds only the bundle hashes for
`docs/03_Requirements_Traceability_Matrix.md`, `traceability/trace_edges.yaml`,
`traceability/generated/evidence_coverage.csv`, and
`traceability/generated/requirements.csv` to their current-main bytes. Every
other artifact hash was revalidated unchanged. Exact-main `ci`
(48560330293), `projectctl-full-regression` (48560330259), and `release`
(48560330282) all succeeded at the current-main commit above.

No tests were rerun or outcomes rewritten as part of this manifest operation.
The bundle remains partial: `DOD-WP-01`, `DOD-WP-06`, and `DOD-WP-07` remain
pending; HTTP/BFF and Temporal propagation, persisted formal-time evidence,
broader downstream adoption and AV-SCEN-01/09/10 remain open. Requirement
evidence stays `EVIDENCE_PENDING`; this refresh does not assert DONE.
