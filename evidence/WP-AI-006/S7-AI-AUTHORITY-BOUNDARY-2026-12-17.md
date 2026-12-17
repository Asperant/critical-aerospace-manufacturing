# AI authenticated authority boundary

Date: 2026-12-17  
Branch: `integration/s7-facility-state-complete`

The Keycloak service-client declaration now gives `cap-ai-intelligence` a
dedicated service identity with no optional capability scopes and without the
default `email` or `profile` scopes. Core's allowed-client list and dispatch
permission mapping remain unchanged. The real-infrastructure integration test
requests the dispatch scope, obtains an ordinary AI token, then submits a
well-formed `DispatchLot@v1` request to Core and requires an authorization
denial.

Verification completed locally:

- Keycloak client reconciliation unit tests: 13 passed.
- Ruff on the new test and reconciliation tests: passed.
- Pyright on the new test and reconciliation tests: 0 errors, 0 warnings,
  0 informations.
- Test-strategy validation: 279 test files across 116 suites, no violations.
- `bash -n infra/compose/stack.sh`: passed.

The real Keycloak-to-Core denial test is registered in the platform runtime
integration suite but was not executed locally because the isolated Compose
stack was unhealthy during this attempt. No AI dispatch grant or successful
AI command execution is claimed.
