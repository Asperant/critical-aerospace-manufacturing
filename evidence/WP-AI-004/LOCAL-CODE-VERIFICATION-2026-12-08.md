# WP-AI-004 local code verification

**Status:** local implementation checks only. This is not Automation/HITL
receiver integration, AV-SCEN-01/04 acceptance, RQ-3 evaluation, or WP completion
evidence.

**Run date:** 2026-12-08 UTC
**Base main revision:** `ff9f4815b2e6fe8f20f5935d8e15759220801bf7`
**Tested source revision:** `388080fa9cf460ffbfd052e89a5bbe4eec8f5144`
**Environment:** Python 3.11.16, locked `ci` project, campaign worktree

## Scope checked

- IC-AI-004 Recommendation and ActionProposal schema validation, exact nested
  field sets, and rejection of command/execution fields.
- Trusted WorldID, base revision, evidence-set, ActionCatalog risk, policy
  assessment and initiating-actor binding supplied outside model output.
- Proposal content digest, bounded validity interval, and stale/expired outcomes
  for changed world, revision, evidence, action/policy context and proposal
  revision.
- Proposal tool dispatch requires trusted context and rejects binding mismatch
  before backend invocation; returned proposal references remain proposal-only.
- Existing WP-AI-002 typed tool contract tests after the stricter proposal
  context boundary was introduced.

## Commands and results

| Check | Result |
|---|---|
| `uv run --project ci --locked python -m pytest -c ci/pyproject.toml services/ai-intelligence/tests/test_action_proposals.py -q` | PASS, 22 tests |
| `uv run --project ci --locked python -m pytest -c ci/pyproject.toml ci/tests/test_ai_tool_contract.py -q` | PASS, 21 tests |
| `uv run --project ci --locked python ci/scripts/check_test_strategy.py` | PASS, 225 test files in 83 suites |
| Ruff on changed AI source and tests | PASS |
| Pyright for AI service and the updated tool-contract suite | PASS, zero findings |
| `uv run --project ci --locked python ci/scripts/static_ratchet.py check` | PASS, no new static findings |
| `uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py` | PASS |
| `PYTHONPATH=ci:ci/scripts:tools/trace/src uv run --project ci --locked python -m cap_trace validate --base origin/main` | PASS, 306 requirements / 3212 edges |
| `projectctl catalog-lint --base origin/main` | PASS, 306 records; existing source metadata gaps remain warnings |
| `projectctl validate` | PASS; existing need-by and canonical requirement-field warnings remain |
| `projectctl startability WP-AI-004` | STARTABLE; DEP-076 is satisfied at its canonical START gate |

The first post-change run exposed two WP-AI-002 proposal-tool tests and three
Pyright call-site findings because those fixtures did not supply the newly
required trusted proposal and actor context. The fixtures were updated to bind
that context; the final focused suite and static checks above pass.

## Acceptance boundary

The checks use local fixtures and a test client. No proposal persistence,
authenticated identity integration, live Automation receiver, approval or
command execution, AV-SCEN-01/04 run, or BENCH-RQ3-001 evaluation was performed.
Downstream execution-time revalidation remains required. No sealed EvidenceID or
post-merge validation is claimed.

## Trace registry follow-up

The official trace seed was regenerated from canonical `docs/03` §17 at source
revision `0054f6ff798d40d63842ba882c8cba0469f03ae2`, recording the implementation
references and planned binding test for FR-AI-009/010.

- `cap_trace drift --strict`: PASS, no drift.
- `cap_trace validate --base origin/main`: PASS, 306 requirements / 3,217 edges.
- Proposal tests after the generated-only update: 22 passed.

The source change only refreshed derived trace data; it did not change runtime
proposal code. CI must still pass on the current PR head.
