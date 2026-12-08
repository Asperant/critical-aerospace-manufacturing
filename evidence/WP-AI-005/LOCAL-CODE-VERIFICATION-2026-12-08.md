# WP-AI-005 local code verification

- Canonical WP: `WP-AI-005`
- Branch: `wp/WP-AI-005-provider-baseline`
- Current main included: `a0e2bd713f1d0dc62f3176c60dac19547d3d8d3c`
- Tested source revision: `056a69c8d8d3b714563190d3e05277ad615a7998`
- Canonical startability: `STARTABLE`.
- Environment: Python 3.11.16, locked `ci` project, isolated Campaign 02 worktree.

## Results

- Focused AI tool contract and AI service tests: 87 passed.
- Test-strategy validation: PASS, 226 test files / 84 suites, no violations.
- Ruff: PASS.
- Pyright for the AI service: PASS, 0 errors, 0 warnings, 0 informations.
- Trace strict drift: PASS, no drift.
- Trace validation: PASS, 306 requirements / 3,230 edges.
- `projectctl validate`: PASS; existing canonical `NEED_BY_AMBIGUOUS` and `REQUIREMENT_FIELDS_MISSING` diagnostics remain warnings.
- Requirement catalog: 306 records pass structural lint. Readiness/evidence is `NOT_CERTIFIED` because canonical revision/status and NFR measurement metadata remain unconfirmed source gaps.
- `projectctl startability WP-AI-005`: `STARTABLE`.
- `projectctl check-done WP-AI-005`: `UNKNOWN` — post-merge evidence is missing (the PR is not merged).
- `git diff --check`: PASS.

The earlier preserved 2026-12-07 runs remain unchanged. Their test-strategy gap is resolved by the current test registration and CI step.

The focused checks were rerun on the merged-current-main branch at the tested source revision above: pytest 87 passed, Ruff passed, Pyright reported zero errors/warnings/information, trace drift and validation passed. The post-merge gate was evaluated and returned UNKNOWN as expected before merge.

## Scope and acceptance limits

This component provides versioned provider/model and behavior identity, a provider-neutral injected call boundary, payload-level source/secret/Oracle/rights attestations, bounded timeout and sanitized failure outcomes, caller-visible provider metadata/raw output, and a deterministic no-LLM triage baseline. The provider call is audited before the injected adapter is invoked.

No approved remote or local provider adapter, trusted source/rights attestation producer, durable AgentRun recorder, repeated-trial study, aggregate uncertainty analysis, real external egress, or AV-SCEN-11 was exercised. Structured output remains validated by the existing orchestrator boundary; a runtime adapter connecting that orchestrator to a configured provider is still application-composition work. `NFR-SEC-009` observed remains null and `NFR-REP-009` evaluation is not claimed. This evidence does not mark the WP DONE.
