# WP-ML-003 current-main code verification — 2026-12-08

## Scope and source

- Canonical WP: `WP-ML-003` — M2 cycle-time / tardiness risk model.
- Base main revision: `f9ca8bb726cf70003d571e8394ae22e65619d745`.
- Tested implementation and traceability revision: `7825b4d2619c3b401827c393314842a06ab5a053`.
- Branch: `wp/WP-ML-003-m2-cycle-time-risk`.
- `projectctl startability WP-ML-003`: `STARTABLE`. DEP-074 and DEP-075 are HARD `MILESTONE_EXIT` gates and do not block implementation start.

## Implemented

- Point-in-time M2 examples bind features and due-date availability to simulation ticks and reject Oracle, future, or post-cutoff input.
- Completed lots produce remaining-cycle-time and due-date-miss labels; incomplete lots are censored. Frozen splits keep each SimulationRun + Lot group together and seal FINAL from this API.
- Deterministic B0 nominal-work, B1 route-family historical-mean, and B2 ridge-regression baselines train on TRAIN only. Interval calibration uses VALIDATION; metrics use TEST.
- Prediction output carries remaining-time intervals, estimated completion time, and due-date risk when a due date is known.
- The deterministic ModelPackage binds estimator, calibration, evaluation, dataset, feature-set, split-manifest, label, runtime, and source lineage.
- M2 contract and leakage tests are declared in the CI test strategy and run in the unit job. FR-ML-002 trace realization points to the implementation and tests; generated trace projections were refreshed.

## Verification results

- `PYTHONPATH=ci:ci/scripts uv run --project ci --locked pytest -q services/ai-intelligence/tests/test_m2_predictive.py`: **7 passed**.
- `uv run --project ci --locked ruff check services/ai-intelligence/src/ai_intelligence/predictive/m2.py services/ai-intelligence/tests/test_m2_predictive.py`: **passed**.
- `uv run --project ci --locked ruff format --check services/ai-intelligence/src/ai_intelligence/predictive/m2.py services/ai-intelligence/tests/test_m2_predictive.py`: **passed**.
- `uv run --project ci --locked pyright --project services/ai-intelligence/pyrightconfig.json`: **0 errors**.
- `uv run --project ci --locked python ci/scripts/static_ratchet.py check`: **passed; no new findings**.
- `uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py`: **passed**.
- `uv run --project ci --locked python ci/scripts/check_test_strategy.py`: **passed; 226 test files / 84 suites**.
- `PYTHONPATH=tools/trace/src uv run --project ci --locked python -m cap_trace validate`: **passed; 306 requirements / 3225 edges**.
- `PYTHONPATH=tools/trace/src uv run --project ci --locked python -m cap_trace drift --strict`: **passed; no drift**.
- `uv run --project ci --locked projectctl validate`: **passed**; existing documentation advisories remain.
- `git diff --check`: **passed**.

## Evidence not produced

- These checks use controlled in-memory fixtures. No simulator-generated or real/public M2 dataset was evaluated, so no benchmark metrics or model-performance claims are made. `BENCH-ML-M2-001` remains unexecuted.
- DEP-074 simulator-data evaluation and DEP-075 MLflow governance remain later-stage gates. This branch does not claim scheduler, online inference, or MLflow integration acceptance.
- The PR is expected to remain Draft until actual benchmark and applicable integration evidence are available. This record is local code verification only and does not certify WP-ML-003 DONE.
