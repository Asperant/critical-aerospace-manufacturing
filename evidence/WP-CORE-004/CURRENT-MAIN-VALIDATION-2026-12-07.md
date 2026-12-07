# WP-CORE-004 current-main owner-scope verification — 2026-12-07

Owner: Asrın Dündar. Canonical main revision: `eaba0c1e00916ccbc6519b69c077d8f98f416a42`.
Implementation PR: #178, merge `d2753de2d6f142fca822c055a6ff6d3a809a40bf`. Existing evidence PR: #179, merge `3242d1f18f1e4f5bbf857d28b21e6b250fb381b8`.

## Current-main test execution

The current-main implementation was tested using one disposable loopback PostgreSQL 18.6 container on port 55441, bound only to `127.0.0.1`. The Core persistence fixtures created isolated databases and separate migration/runtime roles.

Command:

```text
PYTHONPATH=ci:ci/scripts:packages/contracts/src:packages/event-consumer/src:services/manufacturing-core/src:services/operational-twin/src:tools/demo-runtime/src CI_PG_DSN=postgresql://ci:ci@127.0.0.1:55441/ci CORE_TEST_DISPOSABLE=1 uv run --project ci --locked python -m pytest -c services/manufacturing-core/pyproject.toml services/manufacturing-core/tests/test_rework.py services/manufacturing-core/tests/test_lineage.py services/manufacturing-core/tests/persistence/test_rework_persistence.py services/manufacturing-core/tests/persistence/test_lineage_persistence.py services/manufacturing-core/tests/persistence/test_genealogy_queries.py -m 'not integration or integration' -q
```

Result: **138 passed in 21.34 seconds**. The tests cover the existing rework history, split/merge lineage, persistence and genealogy query modules; they do not cover an `ExecuteApprovedReworkDirective` command because no such command/approval binding exists. The disposable container was stopped and removed after the run.

Static checks on the five implementation modules and five focused test modules:

- Ruff check: PASS.
- Ruff format check: PASS (10 files already formatted).
- Pyright: 0 errors, 0 warnings, 0 informations.

The exact-main GitHub workflows for `eaba0c1e00916ccbc6519b69c077d8f98f416a42` succeeded: `ci` 47720094476, `projectctl-full-regression` 47720094433, and `release` 47720094723.

## Local implementation boundary

Current main contains append-only rework history, split/merge lineage, relational persistence, temporal genealogy and equipment exposure queries from PR #178. This run revalidated those executable slices on current main. It did not execute protected rework or use real factory data.

`ExecuteApprovedReworkDirective` remains unimplemented. The repository has no authoritative approved-directive lookup, no lifecycle transition producer interface for this execution, and no frozen protected-command contract binding target, actor, WorldID, proposal/version, state revision, expiry, policy and idempotency. The persisted approval/policy strings remain provenance only. Implementing the command now would invent authority and command semantics.

DEP-029 remains HARD `INTEGRATION@COMPONENT_READY`, with real-lineage consumer evidence required at its later gate. AV-SCEN-01, BENCH-E2E-001 and BENCH-RQ1-001 were not run. No integrated readiness, EV-L5, final acceptance or WP DONE claim is made.

## DoD and lifecycle disposition

`projectctl check-done WP-CORE-004` on this current main returned UNKNOWN because post-merge WP evidence is missing. This current-main run record and EvidenceBundle document the owner-local slice and do not satisfy the missing protected command, integration, EV-L5 evidence or complete selected DoD. Lifecycle remains unverified; no Plane transition was attempted.
