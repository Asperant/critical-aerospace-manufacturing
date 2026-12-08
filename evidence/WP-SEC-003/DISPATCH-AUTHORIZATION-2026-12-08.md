# WP-SEC-003 Core DispatchLot authorization verification

Run date: 2026-12-08  
Implementation revision: `4f6387b` (`[WP-SEC-003] Enforce authorization for dispatch`)  
Test family: `TEST-SEC-003-002` / `TEST-SEC-AUTHZ-NEG` Core-entrypoint subset

## Change

`CoreTransitionService.dispatch_lot` accepted a permission collection but did not
evaluate it before reading or mutating command state. The Core policy catalog now
includes the existing `DispatchLot` action and its already-used
`core.lot.dispatch` permission, and the transition entrypoint authorizes before
command acceptance. A real PostgreSQL negative test verifies that missing or
unrelated permission leaves the command ledger, lot state and outbox unchanged.
Existing accepted-dispatch and active-hold tests continue to exercise the exact
permission path and domain rejection behavior.

## Environment and results

- Disposable PostgreSQL 18 container from `postgres:18-alpine`, image digest
  `sha256:898c60cb390d1085bc97bdd6a1ae968757421df394b071848b52b1c09c89d6a5`.
- Manufacturing Core persistence integration suite: **121 passed**.
- Manufacturing Core non-integration suite: **453 passed**, 121 integration
  cases deselected.
- Core authorization/enforcement unit subset: **178 passed**.
- Test Strategy: **PASS**, 213 test files across 73 suites, 0 violations.
- Pyright for Manufacturing Core: **0 errors, 0 warnings, 0 informations**.
- Ruff check and format check on changed files: **PASS**.
- `projectctl validate`: **PASS** (offline documentation validation only).
- `cap_trace validate --json`: **PASS**, no findings.
- `cap_trace drift --strict`: **PASS**, no drift.
- `git diff --check`: **PASS**.

The disposable PostgreSQL container and its per-test databases and roles were
removed after the run. No shared application database or broker was used.

## Acceptance boundary

This closes the missing Core authorization check for the existing `DispatchLot`
entrypoint. The command methods still receive a permission collection from their
caller. The canonical role-to-permission matrix remains unresolved, and no
server-authenticated ActorContext is wired to this Core command entrypoint; a
caller that can forge that collection is not covered by this test. No HTTP
protected-command route or Automation policy gate is present in this checkout.
The full `TEST-SEC-AUTHZ-NEG`, `AV-SCEN-04`, `BENCH-RQ3-001`, release-bound
measurement and those identity/Automation integrations remain unverified. This
record does not claim WP-TWIN-003 completion, DN-SEC-BASE readiness, WP-SEC-003
DONE or a lifecycle transition.
