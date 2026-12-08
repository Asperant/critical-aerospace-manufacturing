# WP-UI-002 current-main checkpoint — 2026-12-08

Owner: Asrın Dündar. Current main: `bd14cfc64976677b0b14c540b2aad466bcf9b214`.
Corrective PR [#372](https://github.com/Asperant/critical-aerospace-manufacturing/pull/372)
merged at that exact revision. This file records post-merge checks and the
remaining acceptance blockers; it is not a DONE assessment.

## Verification at the merged revision

- PR-head `ci` and `projectctl` workflows passed. PR-head CI run: `48050922177`;
  PR-head projectctl run: `48050922353`.
- Exact-main `ci` run `48051663454`: **success**.
- Exact-main `projectctl-full-regression` run `48051663375`: **success**.
- Exact-main `release` run `48051663336`: **success**.
- Exact-main CI's `t1-integration` job was skipped by the changed-path scope
  gate. No real service integration is claimed.
- The demo-runtime and Operations BFF suites passed **254 tests** on the PR
  source. Ruff, the static ratchet, and test-strategy validation passed; the
  test-strategy check covered 224 files in 82 suites.
- `cap_trace validate` passed at this main revision; `cap_trace drift` reported
  no drift between the trace registry and the RTM.
- `projectctl check-done WP-UI-002` at this revision returned **UNKNOWN**:
  post-merge evidence is missing. No `cap.post-merge-evidence/v1` PASS record is
  published because the selected DoD is not fully evidenced.

## Remaining technical and specification gaps

1. The current Core event payload contracts
   (`services/manufacturing-core/contracts/v1/lot-held.v2.schema.json` and
   `lot-dispatch-authorized.v1.schema.json`) do not carry lot lifecycle,
   execution, hold-state, or route-position fields. The Twin projector
   (`services/operational-twin/src/operational_twin/projector.py`) projects
   hold identifiers/reasons and dispatch identifiers/eligibility, but not
   those facility-state facts. The current equipment projection does not expose
   the top-level `maintenance_state` required by the BFF contract. Consequently
   the corrected reader returns unavailable when it encounters such partial
   rows. This is a source-code assessment; no live demo runtime was started for
   this checkpoint.
2. DOD-WP-01 remains incomplete for the facility-state deliverable while the
   current event-backed projection cannot supply the required fields.
3. DOD-WP-02 remains incomplete: PR #372 did not update the FR-UI-002 trace
   edges. Global trace validation and drift are clean, but the canonical
   requirement remains at its existing allocated / not-yet-executed state.
4. There is a canonical applicability conflict for latency measurement. The
   WP card in `docs/04_Work_Breakdown_Structure.md` selects DOD-WP-01/02/03/04/06/07/12
   and omits DOD-WP-08. `docs/08_Definition_of_Ready_and_Done.md` says DOD-WP-08
   applies to S2 NFR-driven WPs, while `NFR-PERF-005` is class S2 in
   `docs/03_Requirements_Traceability_Matrix.md`. No interpretation is chosen
   here; the accepted-profile p95 measurement remains unexecuted.

## Disposition

Keep WP-UI-002 in `VALIDATING` with orthogonal `BLOCKED` until the canonical
field mapping and DOD applicability are resolved and the required acceptance
evidence is produced. This checkpoint does not advance requirement evidence or
claim integrated facility-state, browser, AV-SCEN-01, DEMO-GS01-001, or latency
acceptance.
