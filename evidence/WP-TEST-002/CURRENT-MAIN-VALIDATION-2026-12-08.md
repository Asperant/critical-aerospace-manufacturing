# WP-TEST-002 current-main validation — 2026-12-08

- Exact source main: `c6f789a6560467d2048a328066ca32e22cce825e`.
- Canonical owner/scope: Asrın Dündar, F1; requirements FR-EVT-006 and NFR-DATA-005; selected DoD DOD-WP-01/02/03/04/06/07/12; verification expectations TEST-DATA-CONTRACTVALID and TEST-EVT-SCHEMA.
- Dependency: DEP-021 HARD/START READY; `projectctl startability WP-TEST-002`: STARTABLE.
- Existing implementation: PR #205; contract/trace evidence was subsequently updated by merged WP-scoped PRs. This validation changes no product code or tests.

## Verification run at exact current main

- `uv run --project ci --locked python -m pytest -q -c ci/pyproject.toml ci/tests/test_wp_test_002_contract_suite.py`: 18 passed in 10.18s.
- `uv run --project ci --locked python -m pytest -q -c ci/pyproject.toml ci/tests/test_contract_compatibility.py ci/tests/test_contract_resolved_compatibility.py ci/tests/test_contract_version_policy.py`: 102 passed in 1.06s.
- `PYTHONPATH=tools/trace/src python -B -m cap_trace validate --json`: PASS, 12 checks, zero findings.
- `PYTHONPATH=tools/trace/src python -B -m cap_trace drift --strict`: PASS, no drift.
- Repository-source `check-done WP-TEST-002`: PASS on this evidence revision at current main; `transition_authorized` remains false because this offline check does not mutate lifecycle state.

## Required exact-main CI

| Workflow | Run | Result | Head SHA |
|---|---:|---|---|
| `ci` | 48005752294 | success | `c6f789a6560467d2048a328066ca32e22cce825e` |
| `projectctl-full-regression` | 48005752372 | success | `c6f789a6560467d2048a328066ca32e22cce825e` |
| `release` | 48005752282 | success | `c6f789a6560467d2048a328066ca32e22cce825e` |

The machine-readable details are in `RUN-TEST-002-CURRENT-MAIN-C6F789A-20261208.json`.

## Acceptance boundary

`TEST-EVT-SCHEMA` passes at the registered CI fixture/schema scope. `TEST-DATA-CONTRACTVALID` remains pending for its canonical EVALUATION / EV-L5 final-evidence scope. NFR-DATA-005 remains `EVIDENCE_PENDING`. This run does not claim runtime broker, database, outbox, downstream-consumer, or final-evidence acceptance.

The prior historical DONE attempt against PR #205 was denied because that merge had two parents (`NON_SQUASH_MERGE_SHAPE`). This validation does not retry that unchanged lifecycle operation. The individual live Plane state was not verified; the last advisory queue read was ambiguous.

Outcome: `OWNER_WORK_COMPLETE_EXTERNAL_ACCEPTANCE_PENDING` for the currently evidenced contract-suite scope; EV-L5 and NFR-DATA-005 acceptance remain external/pending. No owner certification or DONE transition is claimed.
