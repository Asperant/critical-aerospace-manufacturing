# DEP-066 component readiness evidence

- Producer: `DN-AI-ORCH` / `WP-AI-001`.
- Consumer: `DN-AI-RCA`; edge: `DEP-066` (`HARD + START`, `COMPONENT_READY`).
- Tested source: main revision `b0d65ba1a5a9f61ae667c91f16e3ca5d08c4c146`.
- Canonical predicate: “orchestrator state machine tests green.”

## Evidence

- Focused local run: `37 passed` across the typed-tool contract and deterministic
  orchestrator suites.
- Exact-main GitHub CI: run
  [48597579876](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/48597579876),
  job `t1-unit`, step `AI deterministic orchestrator tests (WP-AI-001)` passed
  at the tested source revision.
- The existing orchestrator implementation is already present on main; this
  change adds no duplicate runtime code.

Reproduction command:

```text
PYTHONPATH=ci:services/ai-intelligence/src uv run --project ci --locked python -m pytest -c ci/pyproject.toml ci/tests/test_ai_tool_contract.py services/ai-intelligence/tests/test_orchestrator.py -q
```

This satisfies only `DEP-066` at `COMPONENT_READY`. It does not assert RCA
integration, real Vision evidence, full scenario acceptance, benchmark
acceptance, or `WP-AI-001`/`WP-AI-003`/`WP-AI-006` DONE.
