# WP-EVT-001 post-merge technical DoD assessment

Accountable owner: Asrın Dündar

Assessment basis: merged registry/policy implementation PR #73 (merge SHA
`d8388a7e6c7f5c93ffc3c4343bbe6246a5d0269f`), baseline-fallback PR #232
(merge SHA `86eab529ca86166b0bdde3b619d2a5f2d3817cc0`), exact-main CI at
`e252c731d8ab3e340610ba9d7930ec714c96e5fb`, and the retained scoped
implementation assessment. The live Asrın queue read at 2026-12-07 returned
`AMBIGUOUS` with WP-EVT-001 among multiple candidates and no current task; its
individual lifecycle state remains UNKNOWN.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PENDING | Registry, producer-authority, boundary-validation, compatibility/versioning and deterministic publisher-permission primitives exist. No production async contract/subject binding or installed broker ACL is established. Existing `core.order-query.v1` is synchronous; synthetic async unit inputs remain fixtures. `repo:packages/contracts/` `repo:evidence/WP-EVT-001/CLOSEOUT.md` `repo:evidence/WP-EVT-001/PRODUCER-AUTHORITY-SLICE.md` `repo:evidence/WP-EVT-001/SUBJECT-BINDING-SLICE.md` |
| DOD-WP-02 | PASS | PR #73 reconciled the WP's WBS and FR-EVT-001/006/008, NFR-DATA-005 trace references. Current-main trace validation passes. Requirement evidence stays `EVIDENCE_PENDING`; NFR-DATA-005 has no observed final-evidence measurement. `repo:docs/04_Work_Breakdown_Structure.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `run:47712904276` `pr:73` |
| DOD-WP-03 | PASS | CI 47712904276, projectctl-full-regression 47712904141 and release 47712904248 all succeeded on exact main SHA `e252c731d8ab3e340610ba9d7930ec714c96e5fb`. CI ran the contract-registry compatibility step, contract unit tests, the flake policy gate and the real integration tier. `run:47712904276` `run:47712904141` `run:47712904248` |
| DOD-WP-05 | PENDING | The WP's actual runtime broker enforcement, production async bindings and integrated downstream producer/consumer acceptance are not present. Envelope/domain-event readiness and broker/consumer integration belong to their canonical dependency and consumer scopes. The current CI integration tier does not claim a full EVT-001 integrated scenario. `repo:evidence/WP-EVT-001/CLOSEOUT.md` `repo:docs/05_Dependency_Graph.md` `repo:packages/contracts/README.md` |
| DOD-WP-06 | N/A | This WP supplies a contracts library and deterministic policy tooling, not a runtime service or health endpoint. Runtime observability belongs to the consumer and platform WPs. `repo:evidence/WP-EVT-001/CLOSEOUT.md` `repo:packages/contracts/README.md` |
| DOD-WP-12 | PASS | Synthetic async inputs are unit fixtures only. No fixture is promoted to a production binding, broker acceptance, milestone result or final research evidence. `repo:evidence/WP-EVT-001/CLOSEOUT.md` `repo:evidence/WP-EVT-001/COMPATIBILITY-SLICE.md` |

## Remaining acceptance

The owner-executable registry and policy implementation is assessed complete.
External acceptance remains for complete DN-EVT-CONTRACTS readiness, actual
production async contracts/subjects, broker ACL enforcement and downstream
publisher/consumer integration. The NFR-DATA-005 EV-L5 final-evidence validation
measurement remains unobserved. The current Plane lifecycle is not inferred from
the historical 2026-10-25 assessment or the ambiguous aggregate queue response.
No lifecycle transition or DONE claim is made.
