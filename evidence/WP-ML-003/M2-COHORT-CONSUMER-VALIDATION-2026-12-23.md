# WP-ML-003 M2 cohort consumer validation

Run time: 2026-12-23 02:26 UTC  
Validated source: `main` at `9d0f2838112082bb27d64f06c331e0fcee86bc3d` (merge of PR #659)

## Input artifact

- Path: `/srv/ailab/workspaces/asrin/campaign-control/antigravity/artifacts/WP-ML-003-m2-independent-cohorts-20261223/`
- Cohort manifest SHA-256: `390275743fd525aa24cf01294a7161dc314bd577fdbe895de37f82024922833c`
- Manifest declares 10 disjoint cohort lineage groups and no detected lineage overlap.
- All 10 exports report `BOUND`; all pass `m2_binding_gaps()` with no gaps.

## Verification

The WP-ML-003 consumer on the exact merged main revision loaded the existing exports using `load_history_v3_export()` and grouped them with `m2_lineage_groups_for_history_v3_exports()`.

Observed result:

```text
validated_exports=10 lineage_groups=10 bound_samples=40 m2_binding_gaps=0
```

PR #659 exact-head checks passed, including `ci-scope`, `projectctl`, `t1-static`, `t1-contract`, `t1-unit`, and `ci-gate` (run `51225224209`; `ci-gate` job `158229601179`). The focused local history-v3 and M2 predictive suites passed 30 tests on the PR head before merge.

## Scope of this evidence

This validates export binding and disjoint canonical lineage grouping only. It does not report a trained model, split assignment, baseline comparison, evaluation result, real-factory performance, or final-partition access. No source cohort was regenerated or modified.
