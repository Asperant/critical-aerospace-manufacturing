# WP-VDATA-002 DoD assessment

Accountable owner: Selman Özdemir. Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
Required verification family: TEST-DATA-SPLITLEAK.

The code was merged in PR #320 (main `b88802e`). This PR publishes the sealed
manifests, the `kolektorsdd2@1` DatasetVersion, the leakage report, the CI step and the trace.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | All three 04 deliverables exist. (1) SplitManifest artifacts: `kolektorsdd2-official@1` and `vision-synthetic-sv-split@1`, sealed and digest-pinned. (2) Leakage detector: entity/group overlap and the other overlap checks. (3) FINAL partition access guard: `samples_for`, `require_no_final`. The 04 tasks are done: group-level split policy, overlap detection, the guard, and sealing ahead of M6. `repo:services/vision-service/src/vision_service/splits.py` `repo:services/vision-service/datasets/splits/index.json` `pr:320` |
| DOD-WP-02 | PASS | FR-VIS-012 REALIZED_BY points at the implementation. Coverage is IMPLEMENTED. Evidence stays EVIDENCE_PENDING for BENCH-VIS-001. NFR-DATA-002 (research governance: Asrın) is unchanged. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | PR #320 merged with all required checks green. On main `b88802e`, ci 47868743177, projectctl-full-regression 47868743118 and release 47868743101 succeeded. No quarantine applies (`ci/flaky_tests.yaml` has 0 entries). `pr:320` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | The split tests trigger every leakage finding on a mutated manifest: sample overlap, double assignment, group overlap, identical content across partitions, OOD in TRAIN, unknown, unassigned or excluded-and-assigned sample, invalid partition. They also cover rejected invalid policies, rejected edited, unsealed-moved and leaking manifests, refused non-final purposes and unsealed FINAL reads, and the import's copy and missing-mask rejections. `repo:services/vision-service/tests/test_splits.py` |
| DOD-WP-06 | PASS | `python -m vision_service.splits` reports per-manifest partitions by label, the sealed state and the leakage findings. On failure it exits non-zero with a field-only error. CI runs it in the step "Vision split manifest leakage report (WP-VDATA-002)". `repo:.github/workflows/ci.yml` `repo:services/vision-service/datasets/README.md` |
| DOD-WP-07 | PASS | The runbook covers checking manifests, reading partitions through the guard, the versioning rule and KolektorSDD2 import. No ADR trigger: this implements the approved SplitManifest semantics. `repo:services/vision-service/datasets/README.md` |
| DOD-WP-12 | PASS | The KolektorSDD2 card states that the data is public industrial surface data, not aerospace or NDT. It records the image-level grouping limit and the non-commercial licence. Synthetic and public splits are separate manifests. No evaluation result is claimed. `repo:services/vision-service/datasets/cards/kolektorsdd2-v1.md` |
| TEST-DATA-SPLITLEAK | PASS | Frozen partition entity/group overlap detection against the SplitManifest policy was executed on both sealed manifests, with zero findings. kolektorsdd2-official@1: TRAIN 2011 / CALIBRATION 320 / FINAL_TEST 1004 (the upstream test split). vision-synthetic-sv-split@1: SV-10 absent from TRAIN. Both manifests rebuild exactly from their recorded policies. The check is a deterministic computation over committed manifests and DatasetVersions, so the environment does not change its result. CI re-runs it on every change. `repo:evidence/WP-VDATA-002/SPLITLEAK-REPORT-2026-12-07.json` `repo:services/vision-service/tests/test_splits.py` |

## Remaining acceptance

These stay at their owning gates:
- BENCH-VIS-001.
- INSP-EVAL-PARTITION across ExperimentDefinitions (Asrın, EVALUATION).
- Near-duplicate (non-identical) leakage screening, which KolektorSDD2's image-level grouping does not cover.
