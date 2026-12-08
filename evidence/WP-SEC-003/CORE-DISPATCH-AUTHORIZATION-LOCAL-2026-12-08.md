# WP-SEC-003 — Core DispatchLot authorization negative run

- Run: `RUN-SEC-003-CORE-DISPATCH-2FE2F49-20261208`
- Source main: `9a7a83f13c584e8c45e9c826f21dd0820ff7e733`
- Tested commit: `2fe2f495c168ef23e92621029f6700b345e75c62`
- Evidence bundle: `EVID-WP-SEC-003-CORE-DISPATCH-2FE2F49-20261208`

## Scope and result

This local REAL integration run verifies that the available Core `DispatchLot`
entrypoint denies an empty permission set before creating a command outcome,
outbox event, or lot-state revision. An authorized `core.lot.dispatch` call
then reaches the domain checks and is rejected because the lot has an active
material hold. The existing hold and release authorization persistence tests
also ran in the same focused suite.

`185 passed` across the closed authorization catalog, enforcement wrapper,
real Core hold/release/dispatch persistence negatives, and dispatch transition
acceptance/idempotency tests. The test workload is `TEST-SEC-AUTHZ-NEG`, local
Core entrypoint subset only.

## Reproduction identity

- Command: `CORE_TEST_DISPOSABLE=1 CI_PG_DSN=<disposable-local-postgres> uv run --project ci --locked pytest services/manufacturing-core/tests/test_authz.py services/manufacturing-core/tests/test_authz_enforcement.py services/manufacturing-core/tests/persistence/test_authz_persistence.py services/manufacturing-core/tests/persistence/test_transitions_persistence.py`
- Environment: Asrın Linux workspace on Ubuntu 26.04.1 LTS, kernel `7.0.0-43-generic`; isolated disposable PostgreSQL `18.6-alpine`, image digest `sha256:9ba53c7d41ea093baf5c1ba635ba5434c4f979880527d49bb7d9237d3193085b`, loopback-only port; the test fixture created and removed a uniquely named database and login roles.
- Hardware profile: MC-2 shared Ubuntu workstation; Intel Core i7-9700K, 8 cores / 8 threads. GPU was not used by this CPU/database authorization test.
- Release identity: tested source commit `2fe2f495c168ef23e92621029f6700b345e75c62` on branch `wp/WP-SEC-003-core-dispatch-authorization`.

## Claim boundary and remaining work

This is partial evidence for a real Core service boundary. It does not establish
HTTP authentication or an API bypass test because the Core command HTTP route
and trusted-principal adapter are not present. It does not establish a
canonical role-to-permission mapping, Automation enforcement, HITL approval
binding, AV-SCEN-04, BENCH-RQ3-001, or the H0 100% unauthorized-attempt result.
The exact permission string reuses the existing Core dispatch test input; no
role assignment or identity mapping was added.

`FR-SEC-003` coverage remains `ALLOCATED` and evidence remains
`EVIDENCE_PENDING`. WP-SEC-003 is not complete and no lifecycle transition is
claimed by this run.
