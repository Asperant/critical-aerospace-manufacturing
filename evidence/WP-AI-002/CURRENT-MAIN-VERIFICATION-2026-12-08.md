# WP-AI-002 current-main verification — 2026-12-08

Bound revision: `aec76ac036412bcd2062616ddcbcae5248bc514f` (current main after
PR #351). It includes the WP-AI-001 merge and subsequent unrelated evidence
refreshes. The structured post-merge record binds this exact main revision and
the original WP-AI-002 technical closure
`f8d0b6a364b327c01d06e86c82c8adb584447fdc`.

Requirements (stable IDs, or NONE — reason / control-only scope; checked by TL-13): FR-AI-002, FR-AI-003, FR-SEC-004, FR-SEC-005.

## Results

- Focused AI tool boundary suite on the updated Campaign 02 worktree: **21
  passed**. Command:
  `PYTHONPATH=ci:services/ai-intelligence/src uv run --project ci --locked python -m pytest ci/tests/test_ai_tool_contract.py -q`
- Ruff check and format check passed for the AI tool source, tests and contract suite.
- Pyright for `services/ai-intelligence`: 0 errors, 0 warnings, 0 informations.
- Trace validation against current main: 306 requirements and 3,203 edges passed;
  strict trace drift: none.
- `projectctl validate --json`: PASS for 180 work packages and 306 requirements;
  existing warnings remain diagnostic only.
- `projectctl startability WP-AI-002`: STARTABLE; no canonical HARD+START dependency.
- Exact-main GitHub Actions: `ci` run 47984978259, `projectctl-full-regression`
  run 47984978232, and `release` run 47984978247 all succeeded on the bound
  main SHA. The `ci` run's `t1-unit` job ran the `CI tooling tests` step, which
  executes all `ci/tests`, including `test_ai_tool_contract.py`.

Updated local command output and run metadata are retained in
`evidence/WP-AI-002/POSTMERGE-LOCAL-AEC76AC-20261208/`. The earlier
`POSTMERGE-LOCAL-6D2DBBA-20261208/` folder preserves the first current-main run.

## Acceptance boundary

This is component and contract evidence. The tool ports have no agreed deployed
transport bindings, and AV-SCEN-01 has not been run. The typed ports return
`DEPENDENCY_UNAVAILABLE` when unbound. This record does not claim real-service
integration, consumer acceptance, or WP completion. DEP-064 remains limited to
the contract-ready producer predicate documented in
`evidence/readiness/DN-AI-TOOLCON-DEP-064.json`.
