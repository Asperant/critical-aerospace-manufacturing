# WP-UI-001 acceptance assessment — current main d208968

Source main: `d20896888e2e833378beebb0fbf76fcfce295a05`.
Implementation PRs: #39 (`1e54f9c5cd8ff9f208b422c15093d3d7a3ecf5da`) and #310
(`02594bda79ba2714f5729ecaddfe08821e520336`). Run:
`RUN-UI-001-CURRENT-MAIN-D208968-20261208`.

| DoD | Result | Evidence and boundary |
|---|---|---|
| DOD-WP-01 | PASS | Browser shell, BFF contract, OIDC/session flow, navigation and typed context binding are present. PR #39, PR #310, current-main BFF and browser checks. `repo:services/command-center-web` `repo:services/operations-bff` |
| DOD-WP-02 | PASS | `mfgctl trace validate` and strict drift passed on exact main. Coverage remains `NOT_YET_EXECUTED`; this validation does not promote requirement acceptance. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required `ci`, `projectctl-full-regression` and `release` runs succeeded on exact main. `t1-integration` was skipped by scope; local browser checks are separately recorded. |
| DOD-WP-05 | PENDING | No live Keycloak login, real Core/Twin adapter exchange, or no-fixture F0 E2E/AV acceptance. CHG-035 defines no HTTP route, wire schema, or service-auth mapping. No consumer integration is claimed. `repo:09_change/CHG-035.yaml` `repo:evidence/WP-UI-001/FINAL-ACCEPTANCE-GAPS.md` |
| DOD-WP-06 | PASS | Current-main BFF suite and browser suite passed, including correlation/health and browser-boundary cases. `repo:services/operations-bff/tests/test_observability.py` `repo:services/command-center-web/e2e/command-center.spec.ts` |
| DOD-WP-12 | PASS | Test fixtures and the earlier engineering benchmark are explicitly distinguished from real integrated/final evidence. No factory or production claim is made. `repo:evidence/WP-UI-001/DEVELOPER-CLOSEOUT.md` |

## Exact remaining work

The owner-executable shell, BFF/session behavior, browser harness and local
observability checks have been exercised. Final acceptance still needs a
canonical Core-to-BFF HTTP binding and service-auth contract, a real Core/Twin
consumer path, live identity-provider acceptance, and an integrated no-fixture
scenario. NFR-PERF-014 also needs the accepted LAN/client profile and real
backend data. CHG-035 prohibits inventing those transport details. Do not mark
this WP DONE until those contracts and required evidence exist.

Campaign outcome: `OWNER_WORK_COMPLETE_EXTERNAL_ACCEPTANCE_PENDING`.
