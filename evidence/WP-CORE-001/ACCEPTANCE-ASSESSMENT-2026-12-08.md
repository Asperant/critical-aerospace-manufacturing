# WP-CORE-001 current-main technical acceptance assessment

Prepared by the implementation agent under the authorized Asrın campaign. This is a technical evidence assessment, not a human owner attestation or lifecycle transition.

Implementation PR: #264, merge `a5d1919efa1fc07baa9abee48e87ed9852f48d76`. Current main: `32c40e0052c1ada70dd459c3f43ad46ef6b01c2a`. The exact Core repository/query context boundary and local query acceptance are present. The Core service source and test tree are byte-identical between the local acceptance run at `e8ce42972ba54dfa7731f81b25b55adf396ef9da` and current main `32c40e0052c1ada70dd459c3f43ad46ef6b01c2a`. The WP is **INCOMPLETE_WITH_EXACT_REMAINING_WORK** because DOD-WP-05 is still pending.

Requirements covered by this evidence refresh: `FR-CORE-001`, `FR-CORE-002`. This records evidence bindings only; it changes no requirement semantics or Core behavior.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Canonical domain, query contract, migrations, fixtures, Core context binder and tests exist. The WP repository reference in docs/04 points to these concrete deliverables. `repo:docs/04_Work_Breakdown_Structure.md` `repo:services/manufacturing-core/src/manufacturing_core/domain.py` `repo:services/manufacturing-core/src/manufacturing_core/query_v1.py` `repo:services/manufacturing-core/src/manufacturing_core/http_context.py` `pr:264` |
| DOD-WP-02 | PASS | FR-CORE-001/002 trace rows include the focused current Core run and current bundle; coverage remains EVIDENCE_PENDING for all three owned requirements. Registry views were regenerated on the current-main base and validate without findings. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required CI, full projectctl regression and release workflows succeeded on exact current main `32c40e0052c1ada70dd459c3f43ad46ef6b01c2a`: runs 47943725999, 47943725814 and 47943725876. The focused test run remains bound to `e8ce42972ba54dfa7731f81b25b55adf396ef9da`; Core source/tests are unchanged through `32c40e0052c1ada70dd459c3f43ad46ef6b01c2a`. |
| DOD-WP-05 | PENDING | No real BFF-to-Core HTTP exchange or no-fixture F0 E2E/AV scenario proves promised-consumer usability. WP-UI-001 owns the future BFF context adapter; WP-EVT-002 owns integrated propagation. CHG-035 does not define an HTTP route or wire payload, so this assessment adds none. `repo:docs/04_Work_Breakdown_Structure.md` `repo:project_control/merged_external_bindings.yaml` |
| DOD-WP-06 | PASS | Core retains correlation-aware structured observability and a health surface; existing implementation/evidence remains present and current. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/README.md` `repo:evidence/WP-CORE-001/SLICE3.md` |
| DOD-WP-12 | PASS | PostgreSQL acceptance fixture is synthetic test input and is labeled as such. No factory, final research or production behavior is claimed. `repo:evidence/WP-CORE-001/RUN-CORE-001-CURRENT-MAIN-E8CE429-20261208.json` |

## Current-main verification

- Locked Python 3.11.16 Core context and query contract tests at `e8ce42972ba54dfa7731f81b25b55adf396ef9da`: **48 passed**.
- Disposable PostgreSQL 18.6 normal/re-entrant read-only query and missing-order negative path at `e8ce42972ba54dfa7731f81b25b55adf396ef9da`: **3 passed**. The first local setup attempt reached PostgreSQL's temporary initdb server before the host-TCP listener was ready; no assertion ran. The corrected host-TCP readiness run passed. The attempt history is in the run record.
- Current Core source and test tree are byte-identical through `32c40e0052c1ada70dd459c3f43ad46ef6b01c2a`.
- `cap_trace validate --json` on the current-main base plus this WP's trace update: **PASS**, no findings; `cap_trace drift --strict`: **PASS**.
- Main CI, projectctl-full-regression and release: **PASS** at exact current main `32c40e0052c1ada70dd459c3f43ad46ef6b01c2a`.

## Exact remaining work

Complete WP-UI-001's canonical BFF-to-Core adapter and WP-EVT-002's real HTTP context propagation, then execute the real cross-service/F0 path required by DOD-WP-05. The current binding map identifies `BIND-EVT002-HTTP-BFF`; the runtime transport contract remains unspecified under CHG-035. Do not infer or claim DONE until the required integration evidence exists and the evaluator passes.

The read-only `cap-plane-queue` result was AMBIGUOUS across six other Asrın WPs, so this assessment does not claim WP-CORE-001's live Plane lifecycle state; it remains UNKNOWN here.
