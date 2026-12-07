# WP-CORE-003 current-main validation — 2026-12-07

- Exact tested `HEAD` and `origin/main`: `954ca161562776f6b7e73f423e97a7202c9bf053`.
- Implementation PR #128 merged at `6706249a885cdeea077279e30bd01ebbe04d4d8f`.
- Current Asrın queue read did not expose WP-CORE-003 as a pending candidate; it
  returned multiple other pending WPs. The exact lifecycle state therefore remains
  UNKNOWN in this record.
- Required current-main workflows on exact SHA `954ca161562776f6b7e73f423e97a7202c9bf053`:
  `ci` 47729289810, `projectctl-full-regression` 47729289762, and `release`
  47729289783 — all completed successfully.

Focused tests rerun on exact current main:

```text
Core non-integration suite: 438 passed, 118 deselected
Core command contract suite: 3 passed
Core command persistence integration against disposable PostgreSQL 18.6: 2 passed
```

Commands:

```text
uv run --project ci --locked python -m pytest -c services/manufacturing-core/pyproject.toml services/manufacturing-core/tests -m 'not integration' -q
uv run --project ci --locked python -m pytest -c ci/pyproject.toml ci/tests/test_core_command_contract.py -q
uv run --project ci --locked python -m pytest -c services/manufacturing-core/pyproject.toml services/manufacturing-core/tests/persistence/test_command_persistence.py -m integration -q
```

The PostgreSQL run used `CORE_TEST_DISPOSABLE=1`, a disposable PostgreSQL 18.6
container with unique prefix `cap-asrin-core003-postmerge-20261207`, and the tests'
ephemeral database/roles. The containers were removed after the run. The
persistence tests verified durable accepted outcomes, duplicate idempotency,
same-key conflict, restart lookup, stale rejection and unresolved-effect
persistence.

Post-merge trace validation passed (306 requirements, 3,069 edges); strict trace
matrix drift reported no drift. This is WP-scoped evidence only; downstream
DEP-027/DEP-028 consumer integration and FR-CORE-005 EV-L4 remain pending.
