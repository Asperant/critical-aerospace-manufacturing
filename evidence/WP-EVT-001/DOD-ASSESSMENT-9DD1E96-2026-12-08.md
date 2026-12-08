# WP-EVT-001 selected DoD assessment — main 9dd1e96 — 2026-12-08

Assessment is bound to current main `9dd1e9690c2427774eb1306f0a26d383f8cb2956` and technical closure commit `52ee9d45f17edc43d5a0ccf05fb4ef8319cb720c` (PR #388).

| Selected criterion | Result | Evidence / remaining condition |
|---|---|---|
| DOD-WP-01 | PENDING | Exact subject catalog and publisher-permission projection are implemented and tested. Runtime publisher identities, broker ACL installation, and adoption of these bindings by the actual Core publisher remain unverified. |
| DOD-WP-02 | PASS | `mfgctl trace validate --json` passed all 12 checks with no findings on exact main; strict trace drift reported no drift. |
| DOD-WP-03 | PASS | The exact-main `ci`, `projectctl-full-regression`, and `release` workflows all succeeded. The focused committed-catalog, publisher-permission, contract-CI and registry suite passed 172 tests. |
| DOD-WP-05 | PENDING | No real broker-enforced Core→JetStream→consumer acceptance was executed for these exact subjects. The catalog and pure permission checks do not prove runtime ACL enforcement or consumer adoption. |
| DOD-WP-06 | N/A | The contract/policy package does not create a runtime service or health endpoint. This disposition is supported by `CLOSEOUT.md` and `packages/contracts/README.md`. |
| DOD-WP-12 | PASS | Subject examples are synthetic test fixtures. No production, factory, or final research result is claimed. |

The merged catalog and its local contract validation are complete. The remaining owner-local acceptance is Core publisher adoption plus isolated real JetStream subject/permission acceptance; broker identity and ACL installation remain an external runtime obligation. This assessment does not claim DONE.
