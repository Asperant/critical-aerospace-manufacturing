# WP-ML-005 branch update validation

**Classification:** local code and contract verification only. This is not
post-merge validation, live NATS acceptance, model inference/evaluation, or
completion evidence for WP-ML-005.

- Run date: 2026-12-08 UTC
- Current main: `9a7a83f13c584e8c45e9c826f21dd0820ff7e733`
- Tested branch revision: `97ea35a37c6baa2308ea731094c6c838488d02bd`
- Event name: `PredictionGenerated`

## Checks

| Command | Result |
|---|---|
| `uv run --project ci --locked python -m pytest ci/tests/test_ml_prediction_contract.py ci/tests/test_contract_registry.py -q` | PASS, 113 tests |
| `uv run --project ci --locked python -m unittest discover -s tools/host/plane-transition -p 'test_recovery.py'` | PASS, 11 tests |
| `uv run --project ci --locked python ci/scripts/check_contracts.py` | PASS, 35 schemas and 12 instances |
| `uv run --project ci --locked python ci/scripts/check_test_strategy.py` | PASS, 225 test files in 83 suites |
| `uv run --project ci --locked python ci/scripts/static_ratchet.py check` | PASS, no new findings |
| `uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py` | PASS |
| Ruff check and format check on publisher and contract tests | PASS |
| Pyright on publisher and contract tests | PASS, zero findings |
| `PYTHONPATH=ci:ci/scripts:tools/trace/src uv run --project ci --locked python -m cap_trace validate --base origin/main` | PASS, 306 requirements / 3,224 edges |
| `PYTHONPATH=tools/trace/src uv run --project ci --locked python -m cap_trace drift --strict` | PASS, no drift |
| `projectctl validate` | PASS; existing canonical metadata warnings remain |

## Acceptance boundary

These checks validate the registered `ai.prediction.v1` schema, synthetic M1/M2/M3
fixtures, producer and consumer boundary validation, exact envelope/world/target
revision binding, and the JetStream adapter's event-ID deduplication header using
a test double. They do not exercise a live JetStream delivery, durable outbox,
running AI serving process, M1/M2/M3 inference adapter, or downstream consumer.
DEP-074 and DEP-075 remain M4/M5 milestone-exit gates. The PR remains open and
unmerged; WP completion is not claimed.
