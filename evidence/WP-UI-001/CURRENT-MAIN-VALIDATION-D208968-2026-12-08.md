# WP-UI-001 current-main validation — 2026-12-08

Owner: Asrın Dündar. Source main: `d20896888e2e833378beebb0fbf76fcfce295a05`.
Implementation history: PR #39 (Command Center shell/BFF) and PR #310 (typed
session-derived Core query context binding). The current-main run record is
`RUN-UI-001-CURRENT-MAIN-D208968-20261208.json`.

## Executed on exact current main

- `uv run --project ci --locked python -m pytest -q services/operations-bff/tests`:
  243 passed in 3.65 s; one upstream Starlette deprecation warning.
- `npm run e2e` in an isolated `mcr.microsoft.com/playwright:v1.64.0-noble`
  container, with locked `npm ci`: production build passed and Playwright passed
  28/28 tests (14 Chromium, 14 Firefox, no retries). The test harness ran a real
  BFF process and browsers, while identity, Core and Twin boundaries were
  scripted or fixture-backed as declared in `services/operations-bff/e2e/harness.py`.
- Exact-main GitHub Actions at this revision: `ci` run 48059303455,
  `projectctl-full-regression` run 48059303787 and `release` run 48059303770
  succeeded. The `ci` run's `t1-integration` job was skipped by scope.
- `mfgctl trace validate --json --base origin/main`: PASS, zero findings;
  `mfgctl trace drift --strict`: PASS.

## Acceptance boundary

The browser/BFF results establish only the tested BFF contract and browser
boundary. They do not establish a live Keycloak/Core/Twin path or F0 integrated
scenario. The current Core query is an internal Python contract, and CHG-035
does not define an HTTP route, context wire schema, or service authentication
mapping. The real backend adapter and cross-service acceptance therefore remain
unavailable without a canonical transport binding. The historical engineering
benchmark used fixture readers and is not the accepted LAN/client measurement
for NFR-PERF-014.

Outcome: `OWNER_WORK_COMPLETE_EXTERNAL_ACCEPTANCE_PENDING`. No requirement
coverage is promoted and no real-factory, final-evidence, or DONE claim is made.
