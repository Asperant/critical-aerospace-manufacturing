# WP-CORE-005 dispatch persistence acceptance

This record covers the accepted `DispatchLot` command's Core database and
outbox boundary. It does not claim WP-CORE-005 completion or lifecycle change.

## Executed verification

- Source commit: `55f74d5b098d931f4a3cde3ac838d118cdd6e724`.
- Follow-up commit `8e604428eb00c35c50d81d157288f3e5488476cb` only narrows a
  nullable test-result assertion for static typing.
- Database: disposable PostgreSQL 18.6 container; generated database and roles
  were removed by the test fixture.
- Command: `python -m pytest -c services/manufacturing-core/pyproject.toml services/manufacturing-core/tests/persistence/test_transitions_persistence.py -m integration -q`.
- Result: **5 passed**.
- Final-head Core unit suite: **438 passed, 118 deselected**; pinned CI Pyright:
  **0 errors**.

The added acceptance cases verify that an accepted queued-lot dispatch persists
the `production.lot-dispatch-authorized` v1 event with the accepted lot
revision, world, correlation and command identity; an idempotent retry returns
the original outcome without duplicating the event. A forced duplicate event
identity makes outbox insertion fail and confirms PostgreSQL rolls back the
dispatch state update and command outcome together.

## Scope limits

- This focused run verifies Core persistence. It does not claim a new
  Core-to-Simulator or complete AV-scenario acceptance.
- The WP-CORE-005 WBS states that the selected Core contract sections do not
  define a versioned release event for `ReleaseMaterialHold`. No release event
  was inferred or added; that remains a canonical contract gap.
- No lifecycle state or DONE result is claimed by this local test record.
