# WP-HITL-006 local code verification

- Canonical WP: `WP-HITL-006`
- Branch: `wp/WP-HITL-006-dual-approval`
- Current main included: `e1f1d86e7d4641e091889d1fc09d4200bde2c1ec`
- Tested source revision: `ca5146fe53b12ef8fb59ce0689d14b6d82b6e2ec`
- Canonical startability: `STARTABLE`.
- Environment: Python 3.11.16, locked `ci` project, isolated Campaign 02 worktree.

## Results

- Approval-binding and authority-policy tests: 88 passed.
- Test-strategy validation: PASS, 225 test files / 83 suites.
- Ruff: PASS.
- Pyright: PASS, 0 errors, 0 warnings, 0 informations.
- Trace validation against `origin/main`: PASS, 306 requirements / 3,225 edges.
- `projectctl startability WP-HITL-006`: `STARTABLE`.
- `projectctl check-done WP-HITL-006`: `UNKNOWN`; WP-scoped merged revision, required CI, selected DoD and trace evidence are unavailable before merge.
- `git diff --check`: PASS.

The test suite covers the cross-role critical action policy, exact request and
binding-digest matching, distinct human principals, required-role coverage,
self-approval rejection, service-principal rejection, unauthorized roles, and
same-principal/two-session attempts. The two static type suppressions annotate
the intentional immutable-mutation attempts in negative tests; the runtime
`TypeError` assertions remain active and unchanged in meaning.

## Scope and acceptance limits

The implementation configures critical `ReleaseMachineIsolation/RETURN_TO_SERVICE`
as L3 dual approval under authority policy 1.1.0 and provides a pure quorum
evaluator over trusted persisted approval views. The evaluator does not persist
votes, authenticate actors, check expiry or authorize execution. No live
Automation/HITL integration, AV-SCEN-01 run, or BENCH-RQ3-001 evaluation was
performed. This evidence does not mark the WP DONE.
