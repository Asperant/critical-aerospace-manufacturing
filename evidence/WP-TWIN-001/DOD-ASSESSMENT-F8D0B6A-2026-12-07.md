# WP-TWIN-001 selected DoD assessment — current main `f8d0b6a`

WP owner: Asrın Dündar. This assessment binds the selected local DoD to exact
current-main CI at `f8d0b6a364b327c01d06e86c82c8adb584447fdc`. The real
Core-to-Twin PostgreSQL/JetStream integration result is reused from exact main
`ccd5096e290cd5bc30b076691c51d45ed5552ba7`; the relevant Twin/Core
implementation, contracts and integration-test paths have no source delta at
`f8d0b6a`. It does not promote FR-TWIN-001 or claim integrated AV/E2E acceptance.

| Criterion | Result | Evidence and boundary |
|---|---|---|
| DOD-WP-01 | PASS | Event-derived projection handlers, durable Twin persistence, source EventID/revision ledger and read-only boundary are present. Exact-main Twin local tests passed. |
| DOD-WP-02 | PASS | Trace validation and strict drift pass after rebinding the current-main run and evidence bundle. FR-TWIN-001 remains EVIDENCE_PENDING; FR-TWIN-002 and FR-TWIN-009 retain scoped CURRENT dispositions. |
| DOD-WP-03 | PASS | `ci` 47877290115, `projectctl-full-regression` 47877290072 and `release` 47877289940 succeeded on exact main `f8d0b6a364b327c01d06e86c82c8adb584447fdc`. |
| DOD-WP-05 | PASS | The real PostgreSQL + JetStream Core outbox → durable Twin projection and real PostgreSQL projection tests passed at exact main `ccd5096`. The required implementation, contract and test paths are byte-identical at `f8d0b6a`; the f8d0b6a CI integration job was skipped and is not counted as a run. |
| DOD-WP-06 | PASS | The exact-main Twin local projection test step passed; existing freshness and degraded-state instrumentation remains in scope. |
| DOD-WP-12 | PASS | The CI integration uses disposable test data. No real-factory or final research claim is made. |

Formal AV-SCEN-01/E2E-01, EV-L5, deployed identity acceptance, broader event
family acceptance and global dependency readiness remain pending. This
assessment does not claim WP-TWIN-001 is DONE.
