# WP-ML-001 post-merge DoD assessment

Date: 2026-12-19  
Merged technical closure: `bf6387ea8f82add3801b62a389c68b4fed6c262a` (PR #550)

## Selected DoD

- **DOD-WP-01 — PASS.** History-derived feature/label and partition-aware dataset implementations are present at the `REALIZED_BY` repository references for FR-ML-007 and FR-ML-008. M2/M3 data execution remains pending; their builders are implemented without fabricated history or labels.
- **DOD-WP-02 — PASS.** PR #550 replaced the two remaining `TBD_BY_IMPLEMENTATION` references, records both requirements as `IMPLEMENTED` with `EVIDENCE_PENDING`, and regenerated the trace registry and views. This preserves the distinction between code and evaluation evidence.
- **DOD-WP-03 — PASS.** The exact-main CI run 50515009077, full projectctl regression 50515009169, and release run 50515009101 all succeeded on `bf6387ea8f82add3801b62a389c68b4fed6c262a`.
- **DOD-WP-04 — PASS.** The merged ML tests exercise future-label/time-window behavior, split-manifest digest and group binding, leakage rejection, invalid provenance, and FINAL partition denial. The exact-main CI unit suite passed.
- **DOD-WP-06 — N/A.** WP-ML-001 provides offline dataset and training/evaluation pipeline code, not a deployed runtime service with a health endpoint. Model inference service behavior belongs to the separate WP-ML-005 scope. Supporting scope reference: `services/ai-intelligence/README.md`.
- **DOD-WP-07 — PASS.** The AI Intelligence README and `S7-TRAINING-BOUNDARY-2026-12-18.md` document training inputs, lineage boundaries and evaluation restrictions.
- **DOD-WP-12 — PASS.** The preserved M1 run is explicitly synthetic-simulator-only; it records Oracle exclusion, FINAL isolation, mixed metrics, and no model promotion or factory-performance claim. No ineligible M2/M3 export was used.

## Evidence boundary

The M1 artifacts and DEV/CAL diagnostics remain preserved. FR-ML-007/008 stay `EVIDENCE_PENDING`: eligible authenticated M2/M3 exports and their complete evaluation evidence have not been delivered. FINAL remains sealed. This assessment does not claim M1 promotion, M2/M3 training, performance acceptance, or factory outcomes.
