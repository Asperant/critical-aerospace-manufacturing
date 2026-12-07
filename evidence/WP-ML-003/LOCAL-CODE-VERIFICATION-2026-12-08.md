# WP-ML-003 local code verification — 2026-12-08

## Scope and source

- Canonical WP: `WP-ML-003` (M2 remaining cycle-time / tardiness risk model).
- Initial base revision: `bfd203169000f575f21d3703b0c28cc21b12f6e0`.
- Updated against current main `32c40e0052c1ada70dd459c3f43ad46ef6b01c2a` (merge commit `737b97ce573a60033db58ab8d62560757faca2e4`).
- Branch: `wp/WP-ML-003-cycle-time-risk`.
- `projectctl startability WP-ML-003`: `STARTABLE`; DEP-074 and DEP-075 remain HARD `MILESTONE_EXIT` dependencies, not START blockers.

## Implemented and checked locally

- Point-in-time feature cutoff and provenance checks reject Oracle, future, and post-cutoff data. Nominal remaining work and due-date availability carry timestamps too.
- Completed-lot labels use simulation time and require completion after prediction time. Incomplete lots remain censored.
- Frozen split assignments group by `SimulationRun + Lot`; `FINAL` is sealed from this API.
- Deterministic B0 nominal-work, B1 route-position/product-family historical mean, and B2 ridge regression baselines fit from TRAIN only. Interval calibration uses VALIDATION only; reported test evaluation uses TEST only.
- Predictions include remaining cycle time, estimated completion time, an interval, and due-date risk when a due date is available. Training/evaluation does not choose a promotion or operational decision threshold.
- A deterministic checksummed M2 ModelPackage binds model parameters, calibration, evaluation, dataset, feature-set, label-definition, split, runtime, and source-revision lineage.

The tests use controlled in-memory fixtures only. They are software checks, not simulator or factory performance evidence.

## Verification results

- Focused M2 tests: **7 passed**.
- Pyright: **0 errors**.
- Ruff lint and format: **passed**.
- Static ratchet: **passed**, with no new findings.
- Architecture boundary rules: **passed**.
- Contract validation: **passed**, 34 schemas and 12 instances.
- `projectctl validate`: **passed**; existing documentation advisories remain.
- Trace validation: **passed**, 306 requirements / 3168 edges.
- Strict trace drift: **passed**, no drift.
- Test-strategy coverage: **failed** because `services/ai-intelligence/tests/test_m2_predictive.py` has no declared suite in `ci/test-strategy.json`.

## Evidence not produced

- No simulator-generated or real/public M2 dataset was available, so no benchmark metrics or performance claims are made.
- No service/online inference, Scheduler integration, or MLflow registry integration was run. DEP-074 and DEP-075 retain their canonical later-stage gates.
- No CI run or merge validation was completed. The shared test-strategy file is unchanged while concurrent PRs #334 and #180 modify it; the test-suite declaration must be reconciled after that overlap resolves.
- This record is local verification evidence only; it does not certify WP-ML-003 DONE.
