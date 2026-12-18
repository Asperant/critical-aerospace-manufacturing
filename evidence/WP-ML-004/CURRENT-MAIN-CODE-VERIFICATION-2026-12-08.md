# WP-ML-004 current-main code verification — 2026-12-08

**Status:** local component and fixture verification only. This record is not a BENCH-ML-M3-001 result, target-environment acceptance, model promotion, or WP completion evidence.

**Run time:** 2026-12-08 17:01 UTC

**Base main revision:** `785b7978df55afc3fbbd726f7a6f943582bd1c80`

**Refreshed PR base before publication:** `6899ddfc13070b088ffb6ba360413d9fa2c04564` (merged evidence-only WP-EVT-003 update; no overlapping implementation files)

**Verified implementation revision:** `89bb87b434bfb2c66a437badd13e2ac697b4bd83`

**Branch:** `wp/WP-ML-004-m3-quality-risk`

**Environment:** Campaign 02 isolated worktree, locked `ci` project, Python 3.11

**Startability:** `projectctl startability WP-ML-004` returned `STARTABLE`; DEP-074 and DEP-075 remain HARD `MILESTONE_EXIT` gates.

## Implemented

- M3 predicts the canonical `defect_present_at_next_inspection` target for a SerializedComponent. Offline labels are separate from inference inputs and require simulator Oracle or generated-artifact truth provenance.
- Typed feature provenance and prediction-time cutoffs reject Oracle, scenario identity, upcoming inspection/Vision outcomes, and future features. Frozen component-group partitions keep FINAL sealed.
- B0 global/route prior, B1 historical machine/recipe prior, B2 logistic regression, and B3 deterministic gradient-boosted trees fit TRAIN only. Model predictions must be later than the latest training-label observation; calibrated predictions and TEST evaluation must also be later than the validation-label cutoff. The package retains learned parameters, not raw training labels.
- Isotonic calibration uses VALIDATION and rejects balanced, oversampled, or unknown validation prevalence. Benchmark eligibility requires representative prevalence in both VALIDATION and TEST; fixture-only metrics are explicitly ineligible for benchmark claims.
- TEST reporting includes PR-AUC, budget precision/recall/specificity, Brier score, log loss, calibration error, risk lift, lead time, and machine/recipe/process-family/defect-family/load-regime slices.
- The deterministic M3 ModelPackage binds target, estimator, calibration, evaluation identity, dataset, feature/label/taxonomy versions, split, source revision, training cutoff, and runtime environment. Evaluation identity is checked against the packaged estimator and calibrator. Training/evaluation do not promote a model or authorize manufacturing action.
- CI and test-strategy registration were added. FR-ML-003 records the implementation and pending benchmark/runtime work; generated trace projections were refreshed.

## Verification results

- `PYTHONPATH=ci:ci/scripts uv run --project ci --locked python -m pytest -c ci/pyproject.toml services/ai-intelligence/tests/test_m3_predictive.py -q -p pytest_quarantine`: **10 passed**.
- `uv run --project ci --locked ruff check services/ai-intelligence/src/ai_intelligence/predictive/m3.py services/ai-intelligence/tests/test_m3_predictive.py`: **passed**.
- `uv run --project ci --locked ruff format --check services/ai-intelligence/src/ai_intelligence/predictive/m3.py services/ai-intelligence/tests/test_m3_predictive.py`: **passed**.
- `uv run --project ci --locked pyright --project services/ai-intelligence/pyrightconfig.json`: **0 errors, warnings, or informations**.
- `uv run --project ci --locked python ci/scripts/static_ratchet.py check`: **passed; no new findings**.
- `uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py`: **passed**.
- `uv run --project ci --locked python ci/scripts/check_test_strategy.py`: **passed; 226 test files / 84 suites**.
- `uv run --project ci --locked python ci/scripts/check_contracts.py`: **passed; 35 schemas / 12 instances**.
- `PYTHONPATH=ci:ci/scripts uv run --project ci --locked python -m unittest discover -s tools/host/plane-transition -p 'test_*.py'`: **314 passed** after restoring the WBS provenance pin.
- `PYTHONPATH=ci:ci/scripts uv run --project ci --locked python -m pytest evidence/CTRL-HOST-031/tests -q -p pytest_quarantine`: **6 passed**.
- `PYTHONPATH=ci:ci/scripts:tools/trace/src uv run --project ci --locked python -m cap_trace validate --base origin/main`: **passed; 306 requirements / 3227 edges**.
- `PYTHONPATH=ci:ci/scripts:tools/trace/src uv run --project ci --locked python -m cap_trace drift --strict`: **passed; no drift**.
- `projectctl validate`: **passed**; existing canonical advisories remain.
- `git diff --check`: **passed**.

## Acceptance not produced

- The worktree contains no approved simulator-generated or real/public M3 labeled dataset; available M3-shaped JSON files are contract fixtures. The tests use controlled in-memory fixtures only.
- The WP-ML-004 WBS repository-reference update is deferred. Updating `docs/04_Work_Breakdown_Structure.md` invalidated the whole-file provenance pin for that source in `project_control/merged_external_bindings.yaml` under CHG-034; GitHub `t1-unit` failed in `test_generated_policy_pins_the_recovery_sources` with `MERGED_BINDING_PROVENANCE_INVALID`. The WBS line was restored to its main value to keep this product PR from changing the control-plane mapping. DOD-WP-01 therefore remains incomplete until an authorized control-plane refresh handles the pin.
- `BENCH-ML-M3-001` was not executed. No benchmark metrics, performance claims, or accepted taxonomy alignment are asserted. A real defect-taxonomy version must be supplied by the approved Vision/simulator data source; the test taxonomy is fixture-only.
- DEP-074 simulator-data evaluation and DEP-075 MLflow ModelPackage governance remain pending later-stage gates. No online service, MLflow, downstream scheduler, or consumer integration acceptance is claimed.
- This record does not satisfy post-merge validation or the scoped DoD. The PR must remain Draft until genuine benchmark and applicable acceptance evidence are available.
