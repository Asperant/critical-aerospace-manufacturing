# TEST-CORE-STATEMACHINE — WP-CORE-002

Evidence status: `PARTIAL_CI_EXECUTION`

This artifact records executable local and CI evidence available on 2026-10-27.
It does not claim `DN-CORE-TRANSITIONS` `INTEGRATION_READY`, WP `DONE`, or
post-merge acceptance.

## Scope bound

- WP: `WP-CORE-002`
- Readiness node: `DN-CORE-TRANSITIONS`
- Requirements: `FR-CORE-003`, `FR-CORE-007`, `FR-CORE-008`
- Producer readiness consumed: `DEP-020` / `DN-CORE-LIFECYCLE` at `COMPONENT_READY`
- Producer artifact: `evidence/WP-CORE-009/COMPONENT-READY.md`
- Not consumed as a START blocker: `DEP-019` (`INTEGRATION`)

## Executed local evidence

Commands were run from the repository root:

```text
uv run --project ci --locked python -m pytest \
  -c services/manufacturing-core/pyproject.toml \
  services/manufacturing-core/tests -m 'not integration' -q
309 passed, 37 deselected

uv run --project ci --locked ruff check services/manufacturing-core
All checks passed!

uv run --project ci --locked ruff format --check services/manufacturing-core
34 files already formatted

uv run --project ci --locked pyright \
  --project services/manufacturing-core/pyrightconfig.json
0 errors, 0 warnings, 0 informations

uv run --project ci --locked python -m mfgctl trace drift --strict
no drift between traceability/trace_edges.yaml and docs/03_Requirements_Traceability_Matrix.md §17
```

The focused transition suite is included in the 309 passing tests and covers
all declared legal matrix edges plus negative cases for terminal states,
invalid execution jumps, active holds, unavailable resources, missing
dispatch, missing ReworkDirective and governed reopen.

## PostgreSQL evidence

The real PostgreSQL 18 suite is declared in
`services/manufacturing-core/tests/persistence/test_transitions_persistence.py`.
It covers migration creation/replay, role grants, foreign keys, atomic
hold/release, retained history, revision preservation, idempotency, duplicate
hold rejection, target binding and authorization denial.

At the 2026-10-27 evidence capture, this workspace had no `CI_PG_DSN` and no
`CORE_TEST_DISPOSABLE=1`, so the disposable PostgreSQL run was not executed
locally. The required command is:

```text
CORE_TEST_DISPOSABLE=1 CI_PG_DSN='<disposable-admin-dsn>' \
  uv run --project ci --locked python -m pytest \
  -c services/manufacturing-core/pyproject.toml \
  services/manufacturing-core/tests/persistence -m integration -q
```

Push CI run `40483695799` at commit `506a512034216a1c2451debff0bea6dc5fc3a406`
executed the disposable PostgreSQL 18 suite and the `Core initial migration and
persistence` step passed. The same run was later cancelled by the 20-minute
integration job timeout while installing shared Playwright browsers; therefore
the push `ci-gate`, PR mergeability, merge SHA and post-merge main validation
remained unverified at that capture.

### Current-main post-merge run — 2026-11-23

At source `main` SHA `d6b7c980223432a5efcd92b8c0c969fc3efb91b4`, the focused
transition persistence integration suite was run against a disposable,
loopback-only PostgreSQL 18.6 container. The container was removed after the
run. Command and result:

```text
CORE_TEST_DISPOSABLE=1 CI_PG_DSN='<disposable PostgreSQL 18 admin DSN>' \
  uv run --project ci --locked python -m pytest \
  -c services/manufacturing-core/pyproject.toml \
  services/manufacturing-core/tests/persistence/test_transitions_persistence.py \
  -m integration -q
3 passed in 2.04s
```

This verifies the local Core/PostgreSQL migration and transition-persistence
boundary. Simulator, Scheduler, Automation and full E2E consumer acceptance
remain outstanding; this run does not claim `INTEGRATION_READY` or `DONE`.

## Boundary evidence

- `0004_material_hold` is forward-only and creates a retained hold record with
  a one-active-hold-per-lot partial unique index and command foreign keys.
- Hold placement/release does not overwrite lot lifecycle or execution state.
- Revision tokens remain opaque; transition updates atomically write the base
  lot revision and state-row revision under the existing command ledger.
- Outbox/relay publication is intentionally absent; it remains WP-CORE-005.
- Rework legality is guarded here, while directive execution/history and
  split/merge/genealogy remain outside this WP.
- PR metadata binds the behavior change to `FR-CORE-003`, `FR-CORE-007` and
  `FR-CORE-008` in the template-compatible `Requirements (stable IDs, or
  NONE — reason / control-only scope; checked by TL-13):` field.

## Current-main transition revalidation — 2026-12-07

Source main revision: 496d0be64cf6a29c16be2258d86ed16c962f34bd
Technical implementation merge: d5d72e01fc0f1d8480d20b7538b59b7b4f0f9b46
Run ID: RUN-CORE-002-POSTMERGE-20261207
Evidence ID: EVID-WP-CORE-002-POSTMERGE-20261207

A disposable loopback-only PostgreSQL 18.6 instance was used. The focused
transition matrix and persistence command was:

PYTHONPATH=ci:ci/scripts:packages/contracts/src:packages/event-consumer/src:services/manufacturing-core/src:services/operational-twin/src:tools/demo-runtime/src CI_PG_DSN=postgresql://ci:ci@127.0.0.1:55439/ci CORE_TEST_DISPOSABLE=1 uv run --project ci --locked python -m pytest -c services/manufacturing-core/pyproject.toml services/manufacturing-core/tests/test_transitions.py services/manufacturing-core/tests/persistence/test_transitions_persistence.py -q

Result: 44 passed in 3.63s. Coverage includes all legal transition matrix edges,
terminal and illegal transitions, hold/release/dispatch guards, authorization
denial, idempotent hold/release/dispatch, atomic outbox rollback and retained
hold history. The disposable container and per-test database/roles were removed.

Required main workflows succeeded at the exact source revision:
ci 47718500925; projectctl-full-regression 47718500864; release 47718500849.
This verifies the scoped Core transition/persistence boundary. DEP-019, DEP-028,
DEP-039 and DEP-082 integration acceptance and the broader AV-SCEN-01/E2E-01
consumer paths remain pending; this record does not claim them.

## Current-main transition revalidation — 2026-12-19

Source main revision: `5bbe7727cd974a1f922bfa1fe32e9d0e28d12f50`
Technical implementation merge: `d5d72e01fc0f1d8480d20b7538b59b7b4f0f9b46`
Run ID: `RUN-CORE-002-POSTMERGE-20261219`
Evidence ID: `EVID-WP-CORE-002-POSTMERGE-20261219`

The CI-defined transition and persistence command ran against an isolated,
loopback-only PostgreSQL 18-alpine container, pinned by image digest. Result:

```text
45 passed in 36.17s
```

This revalidates the local Core/PostgreSQL transition boundary at the exact
current-main source revision. Current-main `ci`, `projectctl-full-regression`
and `release` runs also succeeded at that revision. The disposable services,
per-test database and roles were removed. No downstream consumer or factory
acceptance is claimed.
