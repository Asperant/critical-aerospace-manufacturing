# WP-CORE-003 current-main validation — 2026-12-07

- Current `origin/main`: `f239e0ead269917c47325516b035eb5b2555bf6b`.
- Product implementation PR #128 is squash-merged at `6706249a885cdeea077279e30bd01ebbe04d4d8f`; no Core command product code was changed by this evidence refresh.
- Required exact-main workflows all succeeded on `f239e0ead269917c47325516b035eb5b2555bf6b`: `ci` 47784320357, `projectctl-full-regression` 47784320242, and `release` 47784320307.
- The exact-main `ci` run passed unit tests; its integration job was skipped by changed-scope selection because the main update was evidence-only.

## Real PostgreSQL command acceptance

On the exact current source tree, `services/manufacturing-core/tests/persistence/test_command_persistence.py` was run against a disposable loopback PostgreSQL 18 container with `CORE_TEST_DISPOSABLE=1`. Result: 2 passed in 1.97 seconds. The tests verified durable acceptance, same-key idempotent retry, conflicting payload rejection, persistence across a new connection, and stale/unresolved outcomes. The fixture removed its temporary database and roles; the container was removed after the run.

Trace validation passed at this exact main revision: 306 requirements and 3,093 edges. `cap_trace drift --strict` reported no drift between the trace registry and RTM.

A historical run (`40393716176`, head `7f75d9c495ac8f15488b8784bf1fb587a1d52976`) had a passing real PostgreSQL integration job but the aggregate `ci` workflow failed in `t1-unit`; it is not counted as a successful required CI run. The focused PostgreSQL acceptance above and the fresh exact-main workflows provide the current evidence.

DEP-027 / DEP-028 downstream integration and broader FR-CORE-005 EV-L4 evaluation remain pending at their applicable gates. No production/aerospace performance or final research claims are made.
