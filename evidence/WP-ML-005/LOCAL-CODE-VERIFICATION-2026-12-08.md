# WP-ML-005 local code verification

**Status:** local implementation checks only. This is not post-merge validation,
live NATS acceptance, M1/M2/M3 inference evidence, M4/M5 dependency acceptance, or
WP completion evidence.

**Run date:** 2026-12-08 UTC
**Base main revision:** `85903fb95ed9180bba4ff969529fefb8890c22ff`
**Tested source revision:** `84bf6d2fd2ad5eafe1ba84f6825b185c4a66010e`
**Environment:** Python 3.11.16, uv 0.12.13, locked `ci` project

## Scope checked

- Registered `ai.prediction.v1` schema, producer ownership and synthetic M1/M2/M3
  contract fixtures.
- Required model version/package digest, feature and calibration versions,
  target identity, world and input revision context.
- Explicit `UNKNOWN`/`ABSTAIN`, calibrated probability, prediction interval and
  quantile uncertainty forms, including malformed and inconsistent negatives.
- `PredictionGenerated` producer-envelope, world, simulation-run and exact target
  revision binding before publisher invocation.
- JetStream adapter forwards the stable event ID as `Nats-Msg-Id`.

## Commands and results

| Check | Result |
|---|---|
| `uv run --project ci --locked python -m pytest -c ci/pyproject.toml ci/tests -q` | PASS, 896 tests |
| `uv run --project ci --locked python -m pytest -c ci/pyproject.toml ci/tests/test_ml_prediction_contract.py -q` | PASS, 15 tests |
| `uv run --project ci --locked python ci/scripts/check_contracts.py` | PASS, 35 schemas and 12 instances |
| `uv run --project ci --locked python ci/scripts/check_test_strategy.py` | PASS, 224 test files in 82 suites |
| `uv run --project ci --locked python ci/scripts/static_ratchet.py check` | PASS, no new findings |
| `uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py` | PASS |
| Ruff check and format; Pyright for AI service and CI test | PASS, zero Pyright findings |
| `PYTHONPATH=ci:ci/scripts:tools/trace/src uv run --project ci --locked python -m cap_trace validate --base origin/main` | PASS, 306 requirements / 3212 trace edges |
| `projectctl validate` | PASS (offline canonical validation; existing unresolved-need-by and structured-requirement warnings remain) |
| `projectctl startability WP-ML-005` | STARTABLE; no HARD + START blocker |

## Acceptance boundary

The contract and publisher checks use synthetic fixtures and a publisher test
double. No live JetStream delivery, durable outbox, AI serving process, deployed
M1/M2/M3 adapter, MLflow ModelPackage lookup, or downstream consumer was exercised.
DEP-074 and DEP-075 remain their canonical M4/M5 milestone-exit gates. The
contract tests do not establish model performance or factory evidence. No sealed
EvidenceID or post-merge verification is claimed.

## Trace registry follow-up

The official trace seed was regenerated from canonical `docs/03` §17 at source
revision `baeab09a5688626d1c5188b3f1ff1c0084bd1a54`. This generated-only update
records the approved `PredictionGenerated` name and implemented contract and
publisher references for FR-ML-004/005.

- `cap_trace drift --strict`: PASS, no drift.
- `cap_trace validate --base origin/main`: PASS, 306 requirements / 3,212 edges.

The earlier implementation tests remain bound to `84bf6d2`; runtime package
code did not change in the trace seed update. CI must still pass on the current
PR head.
