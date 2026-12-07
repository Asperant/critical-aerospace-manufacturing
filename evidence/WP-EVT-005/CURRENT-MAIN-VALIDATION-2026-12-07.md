# WP-EVT-005 current-main validation — 2026-12-07

- Canonical context and startability were refreshed at exact main `9a51bbc9c1453310d6fe2c623171129f2f0e274a`; owner Asrın Dündar, scope FR-EVT-007, selected DoD DOD-WP-01/02/03/04/06/07/12, DEP-021 READY at START.
- Implementation PR #280 merged as `9a51bbc9c1453310d6fe2c623171129f2f0e274a`; implementation commit `370b85bda7fc3867d6100de91b8eaae4f7f7a8c5`.

## Executed verification at current main

- `uv run --project ci --locked python -m pytest ci/tests/test_architecture_boundaries.py -q`: 7 passed.
- `uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py`: PASS.
- `uv run --project ci --locked python ci/scripts/check_test_strategy.py`: PASS, 204 test files in 63 suites, zero violations.
- Ruff check/format and Pyright for changed checker: PASS; Pyright 0 errors, warnings or informations.
- `uv run --project ci --locked python ci/scripts/static_ratchet.py check`: PASS, no new static findings.
- `PYTHONPATH=tools/trace/src python -B -m cap_trace validate --json`: PASS, zero findings.
- `PYTHONPATH=tools/trace/src python -B -m cap_trace drift --strict`: PASS, no drift.
- `projectctl startability WP-EVT-005`: STARTABLE; DEP-021 is READY at START.
- `projectctl check-done WP-EVT-005`: PASS for the selected DoD and current post-merge evidence.

## Required exact-main CI

| Workflow | Run | Result | Head SHA |
|---|---:|---|---|
| `ci` | 47739637892 | success | `9a51bbc9c1453310d6fe2c623171129f2f0e274a` |
| `projectctl-full-regression` | 47739637859 | success | `9a51bbc9c1453310d6fe2c623171129f2f0e274a` |
| `release` | 47739637921 | success | `9a51bbc9c1453310d6fe2c623171129f2f0e274a` |

## Acceptance boundary

The current static rule slice is verified. `TEST-SEC-SVCID` remains outside this WP’s runtime acceptance per the higher-precedence RTM entry for WP-SEC-002. FR-EVT-007 remains `EVIDENCE_PENDING`; no EV-L3 cross-service integration, deployed identity or runtime authorization result is claimed.

## Lifecycle evaluation

The approved `cap-plane-transition WP-EVT-005 DONE` evaluation used PR `#280` and exact-main CI runs `47739637892`, `47739637859`, and `47739637921`. It returned `DENIED / CRITERION_NOT_CONFIRMED`; no lifecycle transition was verified. The evaluator's WP policy includes `TEST-SEC-SVCID`, while RTM §19.15 assigns that runtime acceptance to WP-SEC-002. No result was inferred for that test or for FR-EVT-007's broader integration acceptance.
