# WP-PLAT-003 post-merge technical DoD assessment

Accountable owner: Yavuz Gümüş

Assessment basis: merged WP-PLAT-003 PRs #185 (bring-up), #237 (Temporal readiness probe), #337
(PostgreSQL probe, squash `4f56e3202eb0f8614f7d09ac852b38df3ec1458f`) and #339 (INTEGRATION runs,
squash `08f896011455dbb9d0685afb7bf396f621b52e3d`), and the required workflows on main `08f8960`.

Scope under CHG-081: the WP card selects DOD-WP-01, 02, 03, 04, 06, 07 and 12, with the
TEST-DEP-PLATFORM family at INTEGRATION. Owner decision (2026-12-08): this package delivers the
composition substrate; four of the nine 02 deployables (command-center-web, operations-bff,
manufacturing-core, digital-twin-service) run in `full`; manufacturing-simulator, vision-service,
ai-intelligence-service, scheduler-service and automation-service join the profiles under their
own work packages, and FR-PLAT-001's complete runtime stays with its capability gate with E2E-01,
AV-SCEN-12 and BENCH-E2E-001. The NFR-DEP-001 measurement on the EVALUATION HardwareProfile is
not claimed; `observed` stays null.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The declared deliverables exist: per-service configuration and health checks for every long-running service (Temporal, Qdrant, MLflow, Keycloak realm as code, PostgreSQL over TCP with a start period), the 02 Sequence I dependency-ordered startup, and the runtime readiness checklist of every runtime edge out of DN-PLAT-INTEG (`stack.sh readiness`). `repo:infra/compose/compose.yaml` `repo:infra/compose/readiness.json` `repo:infra/compose/readiness.py` `repo:infra/compose/stack.sh` |
| DOD-WP-02 | PASS | FR-PLAT-001 and NFR-DEP-001 carry VERIFIED_BY TEST-DEP-PLATFORM and EXECUTED_AS RUN-PLAT-003-DEV-001 and RUN-PLAT-003-INT-001/002 (INT-001 FAILED, kept); the FR-PLAT-001 note states the four composed deployables. Evidence state stays EVIDENCE_PENDING; no EvidenceID is invented. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required workflows succeeded on main `08f896011455dbb9d0685afb7bf396f621b52e3d`: ci run 47940557330 (ci-gate; t1-integration starts `full` and runs the REAL platform tests), projectctl-full-regression run 47940557598 and release run 47940557693. The flaky-test registry is empty. `run:47940557330` `run:47940557598` `run:47940557693` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | Failure paths are tested: broken startup graphs are rejected and the graph has no cycle; the readiness view never reports a missing service healthy; Keycloak rejects a wrong client secret; the PostgreSQL probe fails (2, then 1) while initdb's temporary server runs. On the target environment INT-001's failed smoke rolled the deployment back to the previous release, which succeeded. The simulated-reboot recovery that did not pass in RUN-PLAT-003-DEV-001 is NFR-REL-005 (AV-SCEN-12) and is not claimed. `repo:infra/compose/tests/test_definitions.py` `repo:infra/compose/tests/test_runtime_integration.py` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-001/deploy.record.json` `repo:evidence/WP-PLAT-003/README.md` |
| DOD-WP-06 | PASS | Every long-running service has a Docker health check; `stack.sh up` prints startup-to-healthy seconds (the NFR-DEP-002 metric), `stack.sh status` and `stack.sh readiness` show live health per 05 edge, and the observability runtime the platform depends on is reachable (DEP-011 OK in INT-002); correlated application telemetry is WP-OBS-001. `repo:infra/compose/stack.sh` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/readiness.txt` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/containers.txt` |
| DOD-WP-07 | PASS | The operator guide documents profiles, credentials outside the repository, `up/down/reset/status/readiness/smoke` and the development-mode limits; the orchestrator decision is ADR-0011 and identity ADR-0009; no new decision was taken. `repo:infra/compose/README.md` `repo:docs/adr/0011-docker-compose-runtime-orchestrator.md` `repo:docs/adr/0009-keycloak-identity-architecture.md` |
| DOD-WP-12 | PASS | DEV and INTEGRATION runs are labelled by kind; INT-002 is not presented as the NFR-DEP-002 startup measurement (unchanged containers kept running) nor as the EVALUATION measurement; failed runs are kept. `repo:evidence/WP-PLAT-003/README.md` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/record.json` |
| TEST-DEP-PLATFORM | PASS | INTEGRATION (EV-L3, shared host), release 4f56e32 through the formal deploy path: INT-002 PASS on x86-64 Ubuntu 26.04.1 LTS with Docker 29.9.2 and Compose 5.6.1, no Kubernetes binary or process, no hosted-cloud endpoint, deploy SUCCEEDED with all five stages PASSED, 14 of 14 long-running services healthy, readiness 10 of 10; INT-001 FAILED at smoke and is kept. `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/record.json` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/host.json` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/deploy.record.json` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-001/record.json` |

## Kept open, not hidden

- Simulated-reboot recovery (NFR-REL-005, AV-SCEN-12); MLflow at 81–88 % of its memory limit.
- Dedicated least-privilege roles for Temporal and MLflow (WP-SEC-002).
- Shared-host I/O pressure can delay services (INT-001).
