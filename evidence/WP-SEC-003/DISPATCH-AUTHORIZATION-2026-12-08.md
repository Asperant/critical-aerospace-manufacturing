# WP-SEC-003 Core DispatchLot authorization verification

Run date: 2026-12-08
Implementation revision: `96eb5f1` (`[WP-SEC-003] Enforce DispatchLot command permission`)
Supporting bootstrap-fixture compatibility: `6bd8dbd` (uses the exact command
permission; does not define a runtime identity or role grant).
Test family: `TEST-SEC-003-002` / `TEST-SEC-AUTHZ-NEG` Core-entrypoint subset

## Change

`CoreTransitionService.dispatch_lot` accepted a permission collection but did not
evaluate it before reading or mutating command state. A separate Core command
RBAC map now binds the existing `DispatchLot` command to the already-used
`core.lot.dispatch` permission, and the transition entrypoint authorizes before
command acceptance. The closed governed `AuthorityPolicy` action set is
unchanged. A real PostgreSQL negative test verifies that missing or unrelated
permission leaves the command ledger, lot state and outbox unchanged. Existing
accepted-dispatch and active-hold tests continue to exercise the exact permission
path and domain rejection behavior.

## Environment and results

- Disposable PostgreSQL 18 container from `postgres:18-alpine`, image digest
  `sha256:898c60cb390d1085bc97bdd6a1ae968757421df394b071848b52b1c09c89d6a5`.
- Manufacturing Core persistence integration suite: **121 passed**.
- Manufacturing Core non-integration suite: **440 passed**, 121 integration
  cases deselected.
- Core authorization/enforcement unit subset: **165 passed**.
- Authority Policy suite: **31 passed**; the governed action catalog remains
  unchanged.
- Test Strategy: **PASS**, 214 test files across 74 suites, 0 violations.
- Pyright for Manufacturing Core: **0 errors, 0 warnings, 0 informations**.
- Ruff check and format check on changed files: **PASS**.
- `projectctl validate`: **PASS** (offline documentation validation only).
- `projectctl startability WP-SEC-003`: **STARTABLE**.
- Pre-merge `projectctl check-done WP-SEC-003`: **UNKNOWN**, because required
  post-merge evidence does not exist before merge.
- `cap_trace validate --json`: **PASS**, no findings.
- `cap_trace drift --strict`: **PASS**, no drift.
- `git diff --check`: **PASS**.

The disposable PostgreSQL container and its per-test databases and roles were
removed after the run. No shared application database or broker was used.

- Full platform T1 push integration at `6bd8dbd`, run `47965955507`: **FAIL**.
  The demo seed completed, then the `AV-SCEN-03` browser scenario's `DispatchLot`
  request to the existing Core HTTP route returned **403**. The generated
  `demo-core.env` grants `core.lot.place_hold` only. No dispatch grant or
  role/ActorContext mapping was added; accepted authenticated HTTP dispatch
  remains unverified. T1 unit, contract and static jobs passed on that run.

These results are pre-merge implementation evidence. The PR still requires
current-head CI, mergeability, exact merge-revision verification, and the
canonical post-merge acceptance path.

## Acceptance boundary

This closes the missing Core authorization check for the existing `DispatchLot`
entrypoint. The demo `/v1/commands` HTTP route exists and reaches the Core check,
but its permission collection is process-level configuration rather than a
server-authenticated `ActorContext`. With the current generated demo grant, the
HTTP dispatch is denied as expected. The canonical service/role-to-permission
binding remains unresolved, so a successful authenticated HTTP dispatch cannot
be demonstrated without inventing a grant. The Automation policy gate is absent.
The full `TEST-SEC-AUTHZ-NEG`, `AV-SCEN-04`, `BENCH-RQ3-001`, release-bound
measurement and identity/Automation integrations remain incomplete. This record
does not claim DN-SEC-BASE readiness, WP-SEC-003 DONE or a lifecycle transition.
