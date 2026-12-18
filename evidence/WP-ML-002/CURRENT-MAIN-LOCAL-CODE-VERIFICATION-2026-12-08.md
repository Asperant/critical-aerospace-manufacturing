# WP-ML-002 current-main local code verification

**Status:** focused local implementation and contract verification only. This is not a BENCH-ML-M1-001 result, downstream integration acceptance, model promotion, or WP completion evidence.

**Run time:** 2026-12-08 15:44 UTC
**Base main revision:** `f9ca8bb726cf70003d571e8394ae22e65619d745`
**Verified implementation revision:** `db46ab0adf58bde448733427236fac6be0e1bbd3`
**Environment:** campaign-02 worktree, locked `ci` project, Python 3.11

## Scope checked

- Versioned M1 degradation/failure targets and explicit prediction horizons.
- Point-in-time feature cutoff, Oracle/future-input rejection, censored outcomes, frozen group splits, and sealed FINAL partition.
- Deterministic B0 historical-prior, B1 threshold, and B2 logistic baselines fitted only on TRAIN.
- Validation-only isotonic calibration and TEST-only discrimination/calibration/false-alarm/lead-time metrics.
- Multi-horizon ModelPackage lineage binding for DatasetVersion, FeatureSetVersion, SplitManifest, calibration and source-code identity.
- CI registration of the fixture-only M1 contract tests and trace realization for FR-ML-001.
- No promotion, deployment, operational decision threshold, runtime service integration, or canonical manufacturing state mutation.

## Commands and results

| Check | Result |
|---|---|
| `PYTHONPATH=ci:ci/scripts uv run --project ci --locked python -m pytest -c ci/pyproject.toml services/ai-intelligence/tests/test_m1_predictive.py -q -p pytest_quarantine` | PASS, 13 tests |
| `uv run --project ci --locked python ci/scripts/check_test_strategy.py` | PASS, 226 test files / 84 suites / 0 violations |
| `uv run --project ci --locked ruff check services/ai-intelligence/src/ai_intelligence/predictive services/ai-intelligence/tests/test_m1_predictive.py` | PASS |
| `uv run --project ci --locked ruff format --check services/ai-intelligence/src/ai_intelligence/predictive services/ai-intelligence/tests/test_m1_predictive.py` | PASS, 5 files formatted |
| `uv run --project ci --locked pyright --project services/ai-intelligence/pyrightconfig.json` | PASS, 0 errors / warnings / informations |
| `uv run --project ci --locked python ci/scripts/static_ratchet.py check` | PASS, no new findings |
| `uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py` | PASS |
| `uv run --project ci --locked python ci/scripts/check_contracts.py` | PASS, 35 schemas and 12 instances |
| `PYTHONPATH=tools/trace/src uv run --project ci --locked python -m cap_trace validate --base origin/main` | PASS, 306 requirements / 3,227 edges |
| `PYTHONPATH=tools/trace/src uv run --project ci --locked python -m cap_trace drift --strict` | PASS, no drift |
| `projectctl validate` | PASS, offline canonical validation; existing requirement-field warnings remain |
| `projectctl startability WP-ML-002` | `STARTABLE`; DEP-074 and DEP-075 remain later MILESTONE_EXIT gates |

## Evaluation and data boundary

All 13 tests use fixtures to exercise code mechanics. No external data was used and no predictive performance claim is made. No dataset archive was present in the campaign worktree.

The official [NASA Milling Wear catalog record](https://data.nasa.gov/dataset/milling-wear) describes insert wear measurements supplied by UC Berkeley BEST Lab, marks access public, and points its license field to the general [USAGov government copyright guidance](https://www.usa.gov/government-copyright). The [NASA resource record](https://data.nasa.gov/dataset/milling-wear/resource/823136a6-043e-4ad5-b392-8d4fc68d5ae1) labels its license `other-license-specified`; USAGov explains that content hosted on federal websites is not necessarily a U.S. government work. The supplied records do not establish the dataset rights clearly enough for this campaign to acquire or redistribute the archive, so it was not downloaded.

The required BENCH-ML-M1-001 evidence remains open: an approved/versioned source dataset, a frozen entity/time/scenario split, per-target and per-horizon baseline comparison, and actual discrimination, calibration, operational false-alarm, and event-lead-time results. The tooling reports these metrics but fixture outputs are not benchmark evidence. Runtime/MLflow integration remains a later DEP-075 milestone obligation.

No promotion or DONE status is claimed.

## Current-main refresh

- Current main included: `6fd5fba3980de856eeadb8fedadc8d248f1661c8`.
- Tested source revision: `03528fe226c7eaace88abd9eb15e4ab959f0ee68`.
- M1 tests: 13 passed.
- Test strategy: PASS, 226 files / 84 suites.
- Ruff and Pyright: PASS; Pyright 0 errors, 0 warnings, 0 informations.
- Static ratchet and architecture boundary checks: PASS.
- Contract validation: PASS, 35 schemas and 12 instances.
- Trace drift and `validate --base origin/main`: PASS, 306 requirements / 3,228 edges.
- `projectctl startability WP-ML-002`: `STARTABLE`; DEP-074/075 remain milestone-exit gates.
- `projectctl check-done WP-ML-002`: `UNKNOWN` — post-merge evidence is missing.

No dataset or benchmark was added during this refresh. The rights and frozen-split
gaps described above remain unresolved; these fixture-only checks do not establish
predictive performance.
