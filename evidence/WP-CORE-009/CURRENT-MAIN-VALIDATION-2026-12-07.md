# WP-CORE-009 current-main validation — 2026-12-07

- Canonical context: `projectctl context WP-CORE-009` at current main.
- Startability: `STARTABLE`; `DEP-018` is `READY` at its START gate; `DEP-019` is a later `INTEGRATION` gate and remains `NOT_READY`.
- Owner and scope: Asrın Dündar; minimal Core lifecycle/state component only.
- Implementation PR: #146, merged as `84bebc4d925e0c0c093edeb980195d0b37de4721`.
- Current-main source under test: `2f9e1a3055f72ba17e560db72ef67f121b0d4320` (same as `origin/main` at validation).

The previous 2026-11-25 post-merge snapshot is preserved unchanged at `evidence/archive/WP-CORE-009/POST-MERGE-2026-11-25.json`; this folder contains the single active current post-merge record.

## Executed tests

- `services/manufacturing-core/tests/test_lifecycle.py`: 9 passed.
- Real disposable PostgreSQL 18 `services/manufacturing-core/tests/persistence/test_persistence.py -m integration`: 28 passed.
- Existing WP-CORE-002 transition consumer unit and PostgreSQL tests for DEP-020: 44 passed. This is a consumer-binding check, not a claim that WP-CORE-002 is complete.
- `cap_trace validate --json`: PASS, zero findings.
- `cap_trace drift --strict`: PASS, no drift.

The PostgreSQL container was loopback-only and disposable. The tests created
unique database and restricted migration/runtime roles, then removed the
container, database, and roles. No shared demo or Plane service was used.

## Required exact-main CI

| Workflow | Run | Result | Head SHA |
|---|---:|---|---|
| `ci` | 47731708023 | success | `2f9e1a3055f72ba17e560db72ef67f121b0d4320` |
| `projectctl-full-regression` | 47731707980 | success | `2f9e1a3055f72ba17e560db72ef67f121b0d4320` |
| `release` | 47731708039 | success | `2f9e1a3055f72ba17e560db72ef67f121b0d4320` |

The CI `t1-integration` job was skipped by its path-scope rule on this
 evidence-only main revision. The two focused PostgreSQL integration suites
above were executed directly against isolated infrastructure.

## Acceptance boundary

`DN-CORE-LIFECYCLE` is `COMPONENT_READY` and explicitly binds producer
`WP-CORE-009` to consumer edge `DEP-020` / `WP-CORE-002`. Current consumer tests
pass. `DEP-019` runtime integration readiness remains `NOT_READY`; the broader
FR-CORE-003 trace state remains `EVIDENCE_PENDING`. No transition legality,
full AV-SCEN-01/E2E-01, runtime deployment, or `DONE` claim is made here.
