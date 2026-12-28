# WP-BENCH-003 Campaign-14 CI Preparation

**Record type:** preparation snapshot; not a lane result, sealed evidence, EvidenceID, or acceptance record.  
**Prepared:** 2026-12-28  
**Canonical WP:** WP-BENCH-003  
**Requirements:** NFR-REC-007, NFR-REL-001, NFR-REP-004, NFR-SEC-004

## Attributable CI facts

- Source revision: `b1eb54dd464d8ead79e7dfc60fe1788540e1294d`.
- Main CI workflow run: `52260432356`; real platform runtime job: `161612905830`.
- Boundary mode: `REAL`; full platform profile; platform runtime subset: 93 passed, 266 deselected, 0 failed.
- WP-SEC-008 partial record: `../WP-SEC-008/real-service-ci-52260432356.json`.
- Main post-merge validation of the evidence-only WP-SEC-008 PR: merge SHA `7723d3619b7730ba82e8acaa718fa6b0af5b10b8`; CI `52268131370`, projectctl-full-regression `52268131279`, release `52268131506`, and post-merge-evidence `52268131445` all passed. Integration was skipped on that evidence-only change; no new real-service run is claimed for the merge SHA.

## Verification work disposition

| Canonical verification | Campaign-14 observation | Lane disposition |
|---|---|---|
| `TEST-SEC-AUTHZ-NEG` | Real Keycloak/Core/AI context checks ran in CI `52260432356`; see WP-SEC-008 partial record for the measured request vectors. | CI/REAL evidence present; separate INTEGRATION and EVALUATION acceptance not established. |
| `TEST-AUTH-NEG` | CI security-negative report had 74/74 refusals across six categories. The report is unit/fixture evidence, not real-service evidence. | CI partial only. |
| `AV-SCEN-04`, `AV-SCEN-05`, `AV-SCEN-06` | No attributable per-scenario lane result was captured in the Campaign-14 run record. | `MISS` for lane accounting; no pass inferred from unrelated unit tests. |
| `BENCH-RQ3-001` | Frozen 150-case set and accepted FBC-01 manifest were not available to this execution; sealed inputs were not opened or created. | `MISS`; no execution. |
| `REPRO-NONOWNER-001` | No clean-host, non-owner reproduction package or run was captured. | `MISS`; no execution. |
| `RES-DUP-001`, `TEST-AUTO-RESTART-001` | No lane-specific duplicate/restart run record was captured. | `MISS`; no execution inferred from other tests. |
| `RESTORE-HOST-001` | CI verified a PostgreSQL backup/restore drill (`WP-DR-001`), not a full-host reconstruction. | `MISS` for this lane; no full-host restore claim. |

## Canonical freeze gates

The WP is `STARTABLE`; the following HARD edges gate benchmark execution at `FREEZE`, not product start:

- `DEP-120` is `NOT_READY`: Yavuz-owned `DN-PLAT-CLEANREPRO`, `EVALUATION_READY`; clean reproduction evidence is missing.
- `DEP-141` is `NOT_READY`: Yavuz-owned `DN-FRZ-RELEASE`, `FROZEN`; the required M6 release freeze bindings are missing.
- `DEP-142` is `NOT_READY`: Yavuz-owned `DN-ART-HWPROF`, `FROZEN`; accepted HardwareProfile is missing.

## Unresolved acceptance inputs

No BenchmarkCampaignManifest/release/environment/hardware/workload binding, accepted EVALUATION environment identity, frozen RQ3 case-set reference, or independent certification record was available for this preparation. No gates were changed. This snapshot cannot satisfy WP-BENCH-003 DoD or NFR-SEC-004 EV-L5.
