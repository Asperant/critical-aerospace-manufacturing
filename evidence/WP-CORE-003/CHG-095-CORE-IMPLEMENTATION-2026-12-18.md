# CHG-095 Core schedule activation implementation evidence

Date: 2026-12-18
WP: WP-CORE-003
PR: #491
Code revision tested: `8089835e1bad3a7650ddb652df5337ec86f83d87`
Change control: CHG-095

## Implemented Core boundary

- Versioned `ActivateSchedule@v1` and schedule state event contracts.
- Exact service client/scope, PRIMARY world, independent Validator evidence,
  distinct authenticated human role, policy revision, schedule/proposal binding,
  expiry, and current source revision checks.
- Durable current active fact, append-only activation/invalidation history,
  transactional outbox events, idempotency, and invalidation when the Core source
  revision changes.
- CHG-095 recorded in `09_change/CHG-095.yaml`, `09_change/change_requests.csv`,
  and `docs/09_Change_Control_Process.md`; architecture updates preserve Core,
  Scheduler, Validator, Automation, HITL, and Twin authority boundaries.

## Executed checks

- Focused schedule activation unit suite: 28 passed.
- Ruff and `git diff --check`: passed.
- `projectctl validate`: passed.
- Push CI run `50323118440` on code revision `8089835`: all jobs passed, including
  t1-unit and t1-integration; this exercised Core persistence/outbox migration
  behavior with the CI disposable PostgreSQL environment.
- CI PR run `50326046831` verified the current code and all applicable jobs; its
  unit job rejected the Markdown heading `## Requirements` because TL-13 reads the
  literal `Requirements:` field. The PR body is corrected to the canonical field
  syntax; this push exists to produce a current-head run with that exact payload.

## PR requirement declaration

`Requirements (stable IDs, or NONE — reason): FR-CORE-004, FR-CORE-005, FR-CORE-006, FR-CORE-016, FR-SCH-005`

The matching PR body now carries that literal field; the next pull-request sync run
will evaluate this current body payload.

## Acceptance boundary

This evidence does not claim live schedule activation or positive DispatchLot
runtime acceptance. PR #494 declares the exact `MANUFACTURING_OPERATIONS` role
separately in the canonical Keycloak realm configuration, and PR #502 records
its readback from the isolated S7 Keycloak realm. No human account is assigned,
so a distinct authenticated approver remains unavailable. The
Scheduler/Validator/Automation runtime source adapters and complete positive
end-to-end acceptance remain outstanding. Current head `ff7c46b` includes the
already merged Agent 2 handoff from #493.
No live activation chain is claimed by this PR.
