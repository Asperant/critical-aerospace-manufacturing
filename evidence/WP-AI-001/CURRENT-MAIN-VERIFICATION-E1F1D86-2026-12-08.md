# WP-AI-001 current-main component verification

- Current main included: `e1f1d86e7d4641e091889d1fc09d4200bde2c1ec`.
- Tested source revision: `f9c3f1fc61b28d03714e8569c1b56b1676efdb60`.
- Canonical `projectctl startability`: `STARTABLE` (DEP-064 `CONTRACT_READY`).
- Environment: Python 3.11.16, locked `ci` project, isolated Campaign 02 worktree.

## Results

- Focused typed-tool contract and orchestrator tests: 37 passed.
- Test-strategy validation: PASS, 225 test files / 83 suites.
- Ruff: PASS.
- Pyright for the AI service: PASS, 0 errors, 0 warnings, 0 informations.
- Architecture boundary check: PASS.
- Static ratchet: PASS, no new findings.
- Trace validation against current main: PASS, 306 requirements / 3,225 edges.
- `projectctl validate`: PASS; existing catalog metadata and need-by warnings remain.
- `projectctl check-done WP-AI-001`: `UNKNOWN` — post-merge evidence is missing.

Commands:

```text
PYTHONPATH=ci:services/ai-intelligence/src uv run --project ci --locked python -m pytest -c ci/pyproject.toml ci/tests/test_ai_tool_contract.py services/ai-intelligence/tests/test_orchestrator.py -q
PYTHONPATH=ci uv run --project ci --locked python ci/scripts/check_test_strategy.py
uv run --project ci --locked ruff check ci/tests/test_ai_tool_contract.py services/ai-intelligence/src/ai_intelligence services/ai-intelligence/tests
uv run --project ci --locked pyright --project services/ai-intelligence/pyrightconfig.json
PYTHONPATH=ci uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py
PYTHONPATH=ci uv run --project ci --locked python ci/scripts/static_ratchet.py check
PYTHONPATH=tools/trace/src uv run --project ci --locked python -m cap_trace validate --base origin/main
```

## Acceptance limits

This is component verification only. No integrated `AV-SCEN-01`, `E2E-01`,
`BENCH-E2E-001` or `BENCH-RQ1-001` run was performed. The orchestrator remains
bounded by trusted task policy, budget profile, actor context, and tool registry;
these tests do not claim durable run persistence or protected-action execution.
This evidence does not mark the WP DONE.
