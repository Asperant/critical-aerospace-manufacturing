# WP-CICD-002 — CD to INTEGRATION with immutable artifacts: evidence

Owner: Yavuz Gümüş · supporting reviewer: Asrın (advisory, CHG-018) · F0 · M1 ·
readiness node DN-PLAT-CD · requirements FR-PLAT-004, FR-PLAT-005, NFR-DEP-003.

DEP-002 (the START edge) was clarified and recorded READY by CHG-076
([DEP-002 readiness](DEP-002-START-READINESS.md)).

## Slices

| Slice | Content |
|---|---|
| 1 | `release/images.json` (the image registry) and the registry check; `cap.release-manifest/v1` and `cap.deployment-record/v1`; the manifest builder and validator; the digest-pinned deploy decisions with their record and rollback |
| 2 | `.github/workflows/release.yml` (build once on main, GHCR, SBOM, provenance, attestation, ReleaseManifest), the `CAP_COMPOSE_OVERRIDE` hook of `stack.sh`, CI wiring |
| 3 | `release/README.md` (operator guide and the OD-CICD-01 decision) and `collect_run.py` |
| 4 | the shared-host runs RUN-CICD-002-DEV-003…005, deployed from the published image of a main commit (001/002 were not kept: the harness was still being fixed) |

## Verification

| Asset | Family | Boundary mode | Where it runs |
|---|---|---|---|
| `tools/release/tests/` (TEST-CICD-002-001…004, 98 tests) | TEST-PLAT-CD | FIXTURE_ALLOWED (a fake host); the Compose override test calls the real `docker compose config` | CI t1-unit |
| the `release` workflow dry-run build | TEST-PLAT-CD | REAL image build, nothing pushed | CI, pull requests |
| RUN-CICD-002-DEV-005 | TEST-PLAT-CD, INSP-DEP-HOST instrumentation | REAL | shared host (DEV), after the first publish |

Local at the branch head: 98 release tests passed, `ruff` and strict `pyright` clean on
the package, the static ratchet, `check_test_strategy.py`, `projectctl validate` and the
trace lint pass. On the pull request the `release` workflow's plan and dry-run build
(`release-build (mlflow)`, SBOM and provenance on, nothing pushed) passed.

## Shared-host runs (all kept, failed ones too)

| Run | Result | Why |
|---|---|---|
| RUN-CICD-002-DEV-003 | FAILED at preflight | started before the main `ci` run of the commit had finished, so `ci-gate` did not exist yet; the refusal is correct |
| RUN-CICD-002-DEV-004 | FAILED at smoke | image pulled and running by digest, rollout and health passed; the smoke `TimeoutError` happened under host load (probable cause, not proven) |
| RUN-CICD-002-DEV-005 | **SUCCEEDED** | idle host: preflight, rollout, health, smoke PASSED; migrate SKIPPED (the release binds no schema target); the running container's image is the manifest digest |

Run 005 also records the two refusals (a manual change on the host tree; a digest the
registry does not hold), both FAILED at preflight with nothing rolled out. Host paths and
the host name are redacted. This is a DEV run on the shared host: it is not the INTEGRATION
acceptance (TEST-PLAT-CD / INSP-DEP-HOST) of the requirements.

## INTEGRATION runs (EV-L3, shared host, 2026-12-07)

`collect_run.py <release-run-id> INT-NNN` deploys release `REL-66272f5c5474-47844558405`
(main `66272f5`, schema target `manufacturing-core:0007_lot_lineage`) into the host's
`cap-platform` environment, with the operator's `CAP_MIGRATION_DSN` (role `cap_migrator`) and
`CAP_RUNTIME_ROLE=cap_core_runtime`, and records `migration-status` before and after. Secrets
are redacted; the records stay in the host's release state as well.

| Run | Result | What happened |
|---|---|---|
| RUN-CICD-002-INT-001 | **SUCCEEDED** | refusals correct; all five stages PASSED; migrate was a checksum-verified replay (database already at 0007) |
| RUN-CICD-002-INT-002 | FAILED at rollout | fresh database: migrate **applied 0001…0007** (status EMPTY → CURRENT); `full` did not become healthy while the host disk was saturated (PostgreSQL checkpoint sync 445 s); rollback to INT-001's release also FAILED |
| RUN-CICD-002-INT-003 | **SUCCEEDED** | same release on the database INT-002 migrated: refusals correct, all five stages PASSED (migrate verified 0007, nothing to apply); running images are the manifest digests |

Environment preparation, all operator steps on the environment, none on the source tree:
the Compose volumes predated the current `credentials.env`, so the PostgreSQL `cap` password
and the realm's `cap-platform-smoke` client secret were aligned to it (the two direct attempts
before INT-001, kept in [INTEGRATION-PREP/](INTEGRATION-PREP/), failed on exactly these);
before INT-002 the `cap-platform_postgres-data` volume was removed and the roles
`cap_migrator` (with `CREATE` on the database), `cap_core_runtime` and `cap_twin_runtime` were
created as `demo-migrate` creates them.

## What the deploy command decides

`python -m cap_release deploy` writes a DeploymentRecord for every outcome:

| Situation | Result | Rolled out |
|---|---|---|
| host source tree has any change, or the checkout is not the release commit | FAILED at preflight | nothing |
| release commit not on main, `ci-gate` not success or absent | FAILED at preflight | nothing |
| an image digest is not in the registry, or a reference is a tag | FAILED at preflight | nothing |
| migration fails (a release that binds a schema target) | FAILED at migrate | nothing |
| rollout, health or smoke fails | FAILED, or ROLLED_BACK to the last SUCCEEDED release | the previous release again |
| every stage passes | SUCCEEDED | the digests of the manifest |

The record validator rejects a SUCCEEDED record that has a stage that did not pass, a
host with manual patches or a checkout that differs from the release commit, a release
that is not main-derived, a red `ci-gate` or digests absent from the registry.

## Findings

- **A test found a crash before commit.** A registry file whose top level is a JSON list
  raised `AttributeError` instead of failing closed; it now raises the registry error.
- **A design error caught before it mattered.** Binding the database schema target to the
  repository's migrations would have made `SUCCEEDED` impossible (the migrate stage must
  pass when a target is bound and migration execution is WP-CICD-003). The target is now bound
  only when its owner image is a release image; until then it is `NOT_YET_PRODUCED`.
- **A CI step overrode the job `PYTHONPATH`** (`pytest_quarantine` not importable); fixed and
  the exact CI command reproduced locally.
- **The DEP-002 gate was circular** (its evidence was this package's own deliverable); see
  CHG-076.

## Known limitations

- No application deployable has a Dockerfile, so the only released image is the MLflow image
  built from `infra/compose/mlflow`.
- Deployment from GitHub Actions needs a self-hosted runner on the Integration host
  (DN-PLAT-RUNNER); until then `deploy` is a command on the host.
- Model, workflow, prompt/tool/routing, knowledge-index and configuration-schema versions and
  the database schema target are `NOT_YET_PRODUCED` in the ReleaseManifest; migration execution
  is WP-CICD-003.
- The live rollback needs two published releases; it is covered by the fake-host tests only.
- OD-CICD-01 is decided in `release/README.md`; an ADR follows when the ADR index can admit it
  (WP-DOC-002).
- WP-CICD-002 is F0: DONE needs the integrated acceptance (TEST-PLAT-CD at INTEGRATION,
  INSP-DEP-HOST at EVALUATION) and the NFR-DEP-003 measurement over formal deployments.
  EvidenceState is EVIDENCE_PENDING and `observed` stays null.
