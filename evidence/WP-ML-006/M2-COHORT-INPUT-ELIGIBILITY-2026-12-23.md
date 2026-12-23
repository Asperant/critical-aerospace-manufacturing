# WP-ML-006 M2 cohort input eligibility

Run date: 2026-12-23

## Scope

This records an input eligibility check for the existing Antigravity M2 cohort
exports against the approved SplitManifest v2 path in CHG-134. It is not a
training run, calibration result, model comparison, or WP acceptance record.

## Inputs

- Existing export root: `/srv/ailab/workspaces/asrin/campaign-control/antigravity/artifacts/WP-ML-003-m2-independent-cohorts-20261223/`
- Cohort manifest SHA-256: `390275743fd525aa24cf01294a7161dc314bd577fdbe895de37f82024922833c`
- Source code revision: `868959582eef4e654a74e16a576de85a9396eaf7`
- Existing consumer validation: `evidence/WP-ML-003/M2-COHORT-CONSUMER-VALIDATION-2026-12-23.md`

The ten exports load and resolve to ten disjoint M2 lineage groups. The prior
consumer validation records 40 bound samples, zero M2 binding gaps, and no
lineage overlap. They are synthetic operational history with Oracle data
excluded; they are not real-factory data.

## Attempt and result

The M2 v2 training entry point was invoked with all ten existing exports, the
existing nominal-work profile, and a deterministic whole-lineage partition
assignment (TRAIN 5, VALIDATION 1, CAL 2, TEST 2). Input validation stopped
before dataset construction or training with:

```text
cross-export M2 dataset scenarios must match exactly
```

All exports share scenario ID, version, family, simulator version, and time
unit. Each export has a distinct `scenario.config_sha256`, so the current
consumer deliberately rejects their combination. No split manifest, model,
calibration artifact, metric, or performance claim was produced. No source
export was modified.

## Acceptance boundary

This is an observed consumer compatibility gap between the existing independent
cohort exports and the strict cross-export M2 v2 scenario equality check. The
exports cannot currently support the intended multi-cohort CAL/TEST evaluation
without either new same-configuration exports or an approved, versioned change
to the scenario compatibility rule. No config digest was substituted or
removed, and the source data was not relabeled.
