# TEST-CORE-LIFECYCLE

This runbook verifies the WP-CORE-009 state representation without asserting
transition legality. Legal transition semantics remain owned by WP-CORE-002.

## Focused local verification

Run from repository root:

```bash
uv run --project ci --locked python -m pytest \
  -c services/manufacturing-core/pyproject.toml \
  services/manufacturing-core/tests -m 'not integration' -q
uv run --project ci --locked pyright \
  --project services/manufacturing-core/pyrightconfig.json
uv run --project ci --locked ruff check services/manufacturing-core
uv run --project ci --locked ruff format --check services/manufacturing-core
```

The lifecycle test covers canonical order, lot, and serialized-component
lifecycle values; independent lot/component execution state; immutable
identity/revision and state records; stable JSON serialization; rejection of
unknown values; and the absence of a transition API.

## PostgreSQL verification

The real PostgreSQL fixture applies the forward-only `0003_lifecycle`
migration, verifies lifecycle-state tables and runtime grants, and round-trips
the state records through `CoreRepository.get_state`. It must be run only with
an explicitly disposable PostgreSQL 18 fixture:

```bash
CORE_TEST_DISPOSABLE=1 CI_PG_DSN='<disposable-admin-dsn>' \
  uv run --project ci --locked python -m pytest \
  -c services/manufacturing-core/pyproject.toml \
  services/manufacturing-core/tests/persistence -m integration -q
```

Missing disposable configuration fails the integration tests; it never
becomes a passing skip. Pure unit runs select `-m 'not integration'` and need
no database.

## Current-main post-merge verification — 2026-12-07

Source main SHA: `2f9e1a3055f72ba17e560db72ef67f121b0d4320`.
The focused commands actually executed were:

```bash
uv run --project ci --locked python -m pytest \
  -c services/manufacturing-core/pyproject.toml \
  services/manufacturing-core/tests/test_lifecycle.py -q
# 9 passed

CORE_TEST_DISPOSABLE=1 CI_PG_DSN='<disposable PostgreSQL 18 admin DSN>' \
  uv run --project ci --locked python -m pytest \
  -c services/manufacturing-core/pyproject.toml \
  services/manufacturing-core/tests/persistence/test_persistence.py \
  -m integration -q
# 28 passed
```

The test used a disposable loopback PostgreSQL 18 container and fixture-created
migration/runtime roles. The container, per-test database, and roles were
removed after the run. Current-main CI and complete command/output provenance
are recorded in `CURRENT-MAIN-VALIDATION-2026-12-07.md` and
`RUN-CORE-009-POSTMERGE-20261207.json`.
