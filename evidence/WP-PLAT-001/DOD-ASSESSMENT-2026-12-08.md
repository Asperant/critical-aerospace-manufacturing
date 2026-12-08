# WP-PLAT-001 post-merge technical DoD assessment

Accountable owner: Yavuz Gümüş

Assessment basis: merged WP-PLAT-001 PRs #53 (squash `932edba`) and #55 (host ports), the
composition extended by WP-PLAT-003 and the application deployables, and the required workflows on
main `08f896011455dbb9d0685afb7bf396f621b52e3d`. The INTEGRATION acceptance is
RUN-PLAT-003-INT-002 (WP-PLAT-003 PR #339), which deploys this package's composition.

Scope under CHG-081: the WP card selects DOD-WP-01, 02, 03, 05, 06 and 12, with the
TEST-DEP-PLATFORM family at INTEGRATION. Owner decision (2026-12-08): this package delivers the
Compose definitions, profiles, the Integration composition and its validation; four of the nine
02 deployables (command-center-web, operations-bff, manufacturing-core, digital-twin-service) run
in `full`; the other five join under their own work packages, and FR-PLAT-001's complete runtime
stays with its capability gate (E2E-01, AV-SCEN-12, BENCH-E2E-001). The NFR-DEP-001/002
measurements on the EVALUATION HardwareProfile and INSP-DEP-HOST are not claimed; `observed`
stays null.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The declared deliverables exist: one Compose definition with the eight 02 capability profiles (infra, core, vision, ai, planning, platform, full, e2e), the Integration composition deployed as `full`, startup-to-healthy measurement printed by `stack.sh up`, and profile validation in CI; the mfgctl capability registry (DEP-003) points to the same profiles. FR-PLAT-002, NFR-DEP-001, NFR-DEP-002 and NFR-DEP-006 are implemented behind them; FR-PLAT-001 as decided above. `repo:infra/compose/compose.yaml` `repo:infra/compose/stack.sh` `repo:infra/mfgctl/capabilities.json` `repo:infra/compose/README.md` |
| DOD-WP-02 | PASS | FR-PLAT-001, NFR-DEP-001 and NFR-DEP-006 carry VERIFIED_BY TEST-DEP-PLATFORM with EXECUTED_AS RUN-PLAT-003-INT-001/002 beside the DEV runs; evidence states stay EVIDENCE_PENDING; no EvidenceID is invented. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required workflows succeeded on main `08f896011455dbb9d0685afb7bf396f621b52e3d`: ci run 47940557330 (ci-gate; static profile tests in t1-unit, the REAL `full` profile tests in t1-integration), projectctl-full-regression run 47940557598 and release run 47940557693. The flaky-test registry is empty. `run:47940557330` `run:47940557598` `run:47940557693` `repo:ci/flaky_tests.yaml` |
| DOD-WP-05 | PASS | Post-merge validation on the target environment: RUN-PLAT-003-INT-002 deployed a main release of this composition into the shared host's `cap-platform` environment through the formal deploy path with REAL infrastructure (deploy SUCCEEDED, REAL smoke PASSED, readiness 10 of 10). Consumers use it: the application deployables of other owners run healthy in it, and the demo owner's separate `cap-demo` stack runs from the same `infra/compose/compose.yaml`. `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/record.json` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/containers.txt` `repo:evidence/WP-CICD-002/CONSUMER-cap-demo-2026-12-07.txt` |
| DOD-WP-06 | PASS | Every long-running service has a health check and a memory limit (enforced by a static test); `stack.sh up` reports startup-to-healthy seconds against NFR-DEP-002's 600 s; `stack.sh status` and `mfgctl status` show live state. `repo:infra/compose/tests/test_definitions.py` `repo:infra/compose/stack.sh` `repo:evidence/WP-PLAT-001/RUN-PLAT-001-DEV-001/record.json` |
| DOD-WP-12 | PASS | RUN-PLAT-001-DEV-001 is labelled a DEV observation of the infra profile; the INTEGRATION runs are labelled by kind and INT-002 is not presented as the NFR-DEP-002 or EVALUATION measurement; the failed INT-001 is kept. `repo:evidence/WP-PLAT-001/README.md` `repo:evidence/WP-PLAT-003/README.md` |
| TEST-DEP-PLATFORM | PASS | INTEGRATION (EV-L3, shared host): RUN-PLAT-003-INT-002 PASS on x86-64 Ubuntu 26.04.1 LTS with Docker 29.9.2 and Compose 5.6.1, no Kubernetes binary or process, no VM (`systemd-detect-virt`: none), no hosted-cloud endpoint in the rendered `full` composition, 14 of 14 long-running services healthy; INT-001 FAILED at smoke and is kept. `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/record.json` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-002/host.json` `repo:evidence/WP-PLAT-003/RUN-PLAT-003-INT-001/record.json` |
