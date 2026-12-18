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
- CI PR run `50323130967` had a TL-13 failure because its original GitHub event
  payload lacked the `Requirements:` PR-body field. The live PR body now contains
  `FR-CORE-004, FR-CORE-005, FR-CORE-006, FR-CORE-016, FR-SCH-005`; that old event
  failure is not recorded as a pass.

## Acceptance boundary

This evidence does not claim live schedule activation or positive DispatchLot
runtime acceptance. The exact `MANUFACTURING_OPERATIONS` role is absent from the
current canonical Keycloak configuration, and no human account is assigned. The
Scheduler/Validator/Automation runtime source adapters, activation HTTP boundary,
and Twin projection are still required before positive end-to-end activation and
dispatch acceptance. Current head `996e88a` adds the already merged Agent 2
handoff document to main; its CI is still running, so no current-head pass is
asserted here.
