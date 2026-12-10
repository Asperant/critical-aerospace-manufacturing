# WP-ML-002 local code verification

**Status:** local implementation checks only. This record is not an M1 benchmark result, CI result, integration acceptance, or WP completion evidence.

**Run time:** 2026-12-07 23:19 UTC

**Base main revision:** `bfd203169000f575f21d3703b0c28cc21b12f6e0`

**Tested source tree:** `c065de4c9855f8fbfa3e2d70ff7e3307dee457af` (code and tests; this record was added afterward)
**Environment:** Python 3.11.16, uv 0.12.13, locked `ci` project

## Scope checked

- Point-in-time feature timestamps and Oracle/future-feature rejection.
- Censored outcome handling, future event checks, frozen group-based splits, and sealed `FINAL` access.
- Deterministic B0 historical-prior, B1 threshold, and B2 logistic baselines.
- Validation-only isotonic calibration and frozen `TEST` evaluation metrics.
- Explicit target/horizon output, multi-horizon package ordering, and DatasetVersion/SplitManifest lineage binding.
- No promotion, deployment, operational decision threshold, or canonical manufacturing state mutation.

## Commands and results

| Check | Result |
|---|---|
| `uv run --project ci --locked python -m pytest services/ai-intelligence/tests/test_m1_predictive.py -q` | PASS, 13 tests |
| Pyright on the five new Python files | PASS, 0 errors / warnings |
| `uv run --project ci --locked python ci/scripts/static_ratchet.py check` | PASS, no new findings; repository baseline unchanged |
| Ruff check and format check on the new Python files | PASS |
| `uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py` | PASS |
| `uv run --project ci --locked python ci/scripts/check_contracts.py` | PASS, 34 schemas and 12 instances |
| `PYTHONPATH=tools/trace/src uv run --project ci --locked python -m cap_trace validate --base origin/main` | PASS |
| `PYTHONPATH=tools/trace/src uv run --project ci --locked python -m cap_trace drift --strict` | PASS, no drift |
| `projectctl validate` | PASS (offline canonical validation) |
| `projectctl startability WP-ML-002` | STARTABLE; no HARD + START blocker |
| `uv run --project ci --locked python ci/scripts/check_test_strategy.py` | **FAIL**, new file `services/ai-intelligence/tests/test_m1_predictive.py` is not assigned to a declared suite (214 files / 73 suites checked) |

The test-strategy failure remains a PR gate. `ci/test-strategy.json` is currently being changed by open PRs #334 and #180, so this worktree does not edit that shared file while those changes are unresolved. Add the M1 suite entry and rerun the check after the shared changes settle. GitHub CI has not run.

## Evaluation boundary

All 13 tests use fixture data to verify code paths. They are not frozen-split model performance evidence. No source dataset was acquired and no production or simulated performance claim is made. The NASA Milling Wear record has unresolved dataset/resource license metadata, so its archive was not downloaded or redistributed. The canonical DEP-074 simulator-data evidence is a later MILESTONE_EXIT obligation; no such dataset was available for this implementation run.

Required next evidence includes an authorized, versioned dataset; frozen entity/time/scenario-aware split; per-target/per-horizon B0/B1/candidate comparison; and real metric outputs for discrimination, calibration, false alarms per operational exposure, and event lead time. No promotion or DONE status is claimed.
