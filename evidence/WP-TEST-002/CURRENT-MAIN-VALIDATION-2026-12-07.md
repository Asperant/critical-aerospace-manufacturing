# WP-TEST-002 current-main validation — 2026-12-07

- Exact source main: `1186f27aa5f273f2e21a400f591e0ff901242181`.
- Canonical owner/scope: Asrın Dündar, F1; requirements FR-EVT-006 and NFR-DATA-005; selected DoD DOD-WP-01/02/03/04/06/07/12; verification expectations TEST-DATA-CONTRACTVALID and TEST-EVT-SCHEMA.
- Dependency: DEP-021 HARD/START READY; `projectctl startability WP-TEST-002`: STARTABLE.
- Implementation PR #205 merge: `fe8b7382bbc85da922148c97f6192671ea36e612`; current-main evidence PR #272 merged earlier, with this refresh bound to the later exact main above.

## Executed verification at exact current main

- `uv run --project ci --locked python -m pytest ci/tests/test_wp_test_002_contract_suite.py -q`: 18 passed.
- `uv run --project ci --locked python -m pytest ci/tests/test_contract_compatibility.py ci/tests/test_contract_resolved_compatibility.py ci/tests/test_contract_version_policy.py -q`: 102 passed.
- `PYTHONPATH=tools/trace/src python -B -m cap_trace validate --json`: PASS, zero findings.
- `PYTHONPATH=tools/trace/src python -B -m cap_trace drift --strict`: PASS, no drift.
- `projectctl check-done WP-TEST-002`: PASS for the selected DoD and post-merge record.

## Required exact-main CI

| Workflow | Run | Result | Head SHA |
|---|---:|---|---|
| `ci` | 47742712170 | success | `1186f27aa5f273f2e21a400f591e0ff901242181` |
| `projectctl-full-regression` | 47742712182 | success | `1186f27aa5f273f2e21a400f591e0ff901242181` |
| `release` | 47742712199 | success | `1186f27aa5f273f2e21a400f591e0ff901242181` |

## Acceptance and lifecycle boundary

`TEST-EVT-SCHEMA` passed at its CI fixture/schema scope. `TEST-DATA-CONTRACTVALID` remains pending because canonical RTM §19.16 says the current fixture suite does not establish EV-L5 final-evidence evaluation. NFR-DATA-005 remains EVIDENCE_PENDING.

The DONE evaluator returned `DENIED / NON_SQUASH_MERGE_SHAPE` for historical PR #205, whose merge has two parents. The approved reconciliation helper reuses the same merge-shape check; no state change was verified or retried. Final outcome: `OWNER_WORK_COMPLETE_EXTERNAL_ACCEPTANCE_PENDING`.
