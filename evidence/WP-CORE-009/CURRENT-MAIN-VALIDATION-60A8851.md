# WP-CORE-009 current-main validation — 60a8851 (2026-12-07)

- Canonical owner/scope: Asrın Dündar; the minimal Core lifecycle/state producer only. Legal transition semantics remain in WP-CORE-002.
- Exact remote main under test: `60a8851d43560fc9061ac5fdeaee1a2f044f80eb`. The lifecycle source and tests match merged implementation PR #146 (`84bebc4d925e0c0c093edeb980195d0b37de4721`).
- `projectctl startability WP-CORE-009`: **STARTABLE**. DEP-018 is READY at HARD/START; DEP-019 remains NOT_READY at HARD/INTEGRATION.

## Focused current-main tests

- `tests/test_lifecycle.py`: **9 passed**.
- Real disposable PostgreSQL 18.6 migration/runtime-role and lifecycle persistence (`tests/persistence/test_persistence.py -m integration`): **28 passed**.
- Existing WP-CORE-002 consumer unit suite (`tests/test_transitions.py`): **39 passed**.
- Existing WP-CORE-002 consumer PostgreSQL persistence (`tests/persistence/test_transitions_persistence.py -m integration`): **5 passed**.
- The 44 consumer tests exercise the existing `LotState` producer contract; they do not implement WP-CORE-002 transition semantics in this WP.
- Trace lint: **PASS**, 306 requirements / 3,093 edges. Strict trace drift: **no drift**.

PostgreSQL ran in disposable container `cap-core009-refresh-20261207`, bound to loopback. Test fixtures generated and dropped their databases and restricted roles. The container was removed after the run.

## Exact-main required CI

| Workflow | Run | Result | Head SHA |
|---|---:|---|---|
| `ci` | 47769923538 | success | `60a8851d43560fc9061ac5fdeaee1a2f044f80eb` |
| `projectctl-full-regression` | 47769923508 | success | `60a8851d43560fc9061ac5fdeaee1a2f044f80eb` |
| `release` | 47769923322 | success | `60a8851d43560fc9061ac5fdeaee1a2f044f80eb` |

## Readiness and acceptance boundary

`DN-CORE-LIFECYCLE` remains `COMPONENT_READY`, bound to producer WP-CORE-009 and consumer edge DEP-020 / WP-CORE-002. DEP-019 is a HARD/INTEGRATION runtime gate and remains NOT_READY. Broader `FR-CORE-003` evidence remains EVIDENCE_PENDING for transition and integrated AV-SCEN-01/E2E-01 acceptance. This evidence does not claim those later gates, deployed runtime acceptance, or lifecycle DONE.
