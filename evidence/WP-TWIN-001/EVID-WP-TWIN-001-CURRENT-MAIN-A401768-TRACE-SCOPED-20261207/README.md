# EVID-WP-TWIN-001-CURRENT-MAIN-A401768-TRACE-SCOPED-20261207

Evidence bundle for `RUN-TWIN-001-CURRENT-MAIN-A401768-20261207` at exact main `a4017685f1b392efb154980b328a674697ab5cdf`. It binds the Twin implementation, relevant contracts, test strategy/workflow, assessment and run evidence by content hash. The real PostgreSQL + NATS JetStream Core-to-Twin integration passed at exact main `ccd5096`; all relevant implementation, contract and integration-test paths were unchanged at `a401768`.

The whole RTM, trace registry and generated requirement/evidence views are not pinned as bundle artifacts because they contain independently owned rows that change with other WPs. `projectctl check-done WP-TWIN-001` validates this WP's exact requirement-to-run/bundle rows; `cap_trace validate --json` validates the current registry and generated views.

Formal AV-SCEN-01/E2E-01 and EV-L5 remain pending. This bundle does not claim WP-TWIN-001 DONE, global readiness or factory-data acceptance.
