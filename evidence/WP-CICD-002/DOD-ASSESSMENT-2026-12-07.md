# WP-CICD-002 post-merge technical DoD assessment

Accountable owner: Yavuz Gümüş

Assessment basis: merged WP-CICD-002 PR #324 (squash `21a53071186c3830060c99bbf1b182eaa4ae311e`)
and the required workflows on that main revision. The INTEGRATION runs deployed release
`REL-66272f5c5474-47844558405` (main `66272f5`) into the shared host's `cap-platform`
environment through the formal deploy path (EV-L3, docs/03).

Scope under CHG-081: the WP card selects DOD-WP-01, 02, 03, 05, 06 and 12, with the
TEST-PLAT-CD family at INTEGRATION. INSP-DEP-HOST at EVALUATION and the NFR-DEP-003
measurement over formal deployments stay with their capability and release gates; `observed`
stays null.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The declared deliverables exist: the image registry and its check, `cap.release-manifest/v1` and `cap.deployment-record/v1`, the manifest builder and validator, the digest-pinned `deploy` command with its record and rollback, the `release` workflow (build once on main, GHCR, SBOM, provenance, attestation) and the operator guide with the OD-CICD-01 decision. FR-PLAT-004, FR-PLAT-005 and NFR-DEP-003 have concrete REALIZED_BY. `repo:release/images.json` `repo:tools/release/src/cap_release/deploy.py` `repo:.github/workflows/release.yml` `repo:release/README.md` |
| DOD-WP-02 | PASS | FR-PLAT-004, FR-PLAT-005 and NFR-DEP-003 carry VERIFIED_BY TEST-PLAT-CD / TEST-CICD-002-001…004 and EXECUTED_AS RUN-CICD-002-DEV-005 and RUN-CICD-002-INT-001…003 (INT-002 FAILED, kept). Evidence state stays EVIDENCE_PENDING for the measurement; no EvidenceID is invented. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required workflows succeeded on main `21a53071186c3830060c99bbf1b182eaa4ae311e`: ci run 47889941288 (aggregate ci-gate, release tests in t1-unit), projectctl-full-regression run 47889941223 and release run 47889941340. The flaky-test registry is empty. `run:47889941288` `run:47889941223` `run:47889941340` `repo:ci/flaky_tests.yaml` |
| DOD-WP-05 | PASS | Post-merge validation on the target environment: RUN-CICD-002-INT-003 deployed the main-derived release into `cap-platform` with no mocks in the path (registry pull by digest, REAL PostgreSQL migrate check, Compose rollout, health, REAL smoke) and SUCCEEDED; the running containers are the manifest digests; both refusals (manual host change, unknown digest) failed at preflight. Consumer usability: the demo owner's `cap-demo` stack runs `cap-demo-runtime` and `cap-command-center-web` by digest from a `cap_release` rollout override, healthy since 2026-11-21. `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-003/record.json` `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-003/deploy.record.json` `repo:evidence/WP-CICD-002/CONSUMER-cap-demo-2026-12-07.txt` |
| DOD-WP-06 | PASS | The capability is a command, not a service. Its observable surfaces are the DeploymentRecord of every outcome (stages, results, details, digests, rollback target) in the host's release state and the release workflow's manifest, SBOM and provenance artifacts. NFR-DEP-003 needs the per-deployment record, which exists. `repo:tools/release/src/cap_release/schemas/deployment-record.schema.json` `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-001/deploy.record.json` |
| DOD-WP-12 | PASS | DEV runs (DEV-003…005) and INTEGRATION runs (INT-001…003) are labelled by kind; the environment preparation is disclosed; failed runs and the two failed direct attempts are kept. Nothing is presented as the INSP-DEP-HOST evaluation or the NFR-DEP-003 measurement. `repo:evidence/WP-CICD-002/README.md` `repo:evidence/WP-CICD-002/INTEGRATION-PREP/DEP-REC-20261207T145722Z-1b786edf.json` |
| TEST-PLAT-CD | PASS | INTEGRATION (EV-L3, shared host): INT-001 and INT-003 SUCCEEDED with all five stages PASSED; INT-002 FAILED at rollout under disk saturation and is kept. Unit and fake-host coverage: TEST-CICD-002-001…004 in CI. `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-001/record.json` `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-002/record.json` `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-003/record.json` `repo:tools/release/tests/test_deploy.py` |

## Observations kept

- In the `cap-demo` stack only `demo-core` and `demo-ui` use the `cap_release` override; `demo-bff`,
  `demo-twin` and `demo-relay` run the same digest through a separate override file.
- A fresh PostgreSQL initdb on the loaded host took about 3 minutes, beyond the Compose
  health budget; this belongs to WP-PLAT-003.
