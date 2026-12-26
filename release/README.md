# Release pipeline (WP-CICD-002)

How a main-derived, immutable artifact reaches the Integration host without a manual
source patch (FR-PLAT-004, FR-PLAT-005, NFR-DEP-003; 02, CD and Release Manifest).

```
protected main -> release workflow (build once, digest, SBOM, provenance, attestation)
               -> ReleaseManifest -> cap_release deploy (preflight, migrate, rollout, health,
                                     smoke) -> DeploymentRecord
```

## Parts

| Part | Where | Role |
|---|---|---|
| Image registry | `release/images.json` | the deployable images the pipeline builds; a Dockerfile it does not list fails `registry-check` |
| Build and publish | `.github/workflows/release.yml` | builds each image once on the main revision, publishes to GHCR by digest, attaches SBOM and provenance attestations, signs the provenance, builds the ReleaseManifest. Pull requests that touch release paths only dry-run the build |
| ReleaseManifest | `tools/release/.../schemas/release-manifest.schema.json` (`cap.release-manifest/v1`) | 02's thirteen identities; images pinned by digest, a tag is never an identity; no secret plaintext |
| DeploymentRecord | `.../deployment-record.schema.json` (`cap.deployment-record/v1`) | what one deployment did; `SUCCEEDED` only when every stage passed |
| Deploy | `python -m cap_release deploy` | runs on the target host; pulls digests, never builds |
| Host hook | `infra/compose/stack.sh` (`CAP_COMPOSE_OVERRIDE`) | applies the digest-pinned override; no build runs when it is set |

## Deploying a release

On the Integration host, in a clean checkout of the release commit:

```bash
gh run download <release run id> -n release-manifest-<commit> -D /tmp/rel
PYTHONPATH=tools/release/src python -m cap_release deploy --manifest /tmp/rel/release-manifest.json
```

`deploy` refuses, and records the refusal, unless all of these hold:

- the manifest is valid (digest-pinned references, no secret plaintext, 02's identities present);
- the host checkout equals the release commit and its source tree has **zero** changes (NFR-DEP-003);
- the release commit is on `main` and `ci-gate` is `success` at it (checked through the GitHub API);
- every image digest exists in the registry (CD does not trust tags).

Then it runs, in order: migrate (WP-CICD-003; skipped only when the release binds no schema target),
rollout (a generated Compose override with `image: <repo>@<digest>` and `build` removed),
health (every service of the platform project healthy) and smoke (the REAL checks of
`stack.sh smoke`). A failed rollout, health or smoke stage rolls back to the last
SUCCEEDED release when there is one. Records and manifests are kept in
`${CAP_RELEASE_STATE_DIR:-~/.local/state/cap-release}` (`records/`, `releases/`). Exit
status 0 only for `SUCCEEDED`.

## Database migrations in the deploy path (WP-CICD-003, NFR-DEP-004)

`release/images.json` declares the migration sets a release requires
(`database_migrations`); the manifest binds each set's newest version as its
`database_schema_target` (`manufacturing-core:0007_lot_lineage`), and `deploy` runs the
**migrate** stage for it between preflight and rollout. The stage uses the Core migration
tooling of the release commit (the checkout is the release), through its Python API.

The operator supplies the migration identity and the restricted runtime role; neither has
a default and neither is ever printed:

```bash
export CAP_MIGRATION_DSN=postgresql://<migration role>:<password>@host/<database>
export CAP_RUNTIME_ROLE=<restricted runtime role>
```

**Status surface** (read only):

```bash
PYTHONPATH=tools/release/src python -m cap_release migration-status
```

prints one JSON line per migration set: `state` (`EMPTY`, `BEHIND`, `CURRENT`, `DIVERGED` or
`UNREADABLE`), the applied and pending versions and a detail. Exit status 0 `CURRENT`,
1 `EMPTY` or `BEHIND` (migrations pending), 2 `DIVERGED` or `UNREADABLE`.

**Pre- and post-checks.** Before applying, the ledger must be a prefix of this release's
scripts, version and SHA-256 checksum per position (the checksum is of the script text, as the
tooling records it). After applying, the ledger must equal the release's scripts.

**Halt semantics** (forward only; 02 Expand, Migrate, Contract):

| Situation | What happens |
|---|---|
| the ledger diverges (other version, other checksum, or a version this release does not know) | halt before anything is applied; stage FAILED, nothing rolled out |
| the database cannot be read | halt before anything is applied |
| the manifest target is not this checkout's head | halt before anything is applied |
| a migration fails | halt before the rollout; each migration runs in its own transaction, so earlier ones stay applied and the failing one leaves no trace; the record says where the database was left |
| the database is not at the target after the apply | stage FAILED |
| the database is already at the target | nothing is applied (checksum-verified replay) |
| a later stage fails and the release is rolled back | the schema is **not** reverted; a migration must be backward compatible with the previous release |

No message contains a connection string or a password; only the tooling's own fixed
contract messages and exception class names are surfaced.

## Rolling back to a known-good release (WP-CICD-005, NFR-REC-005)

```sh
git worktree add --detach ../deploy-<commit> <target-release-commit>   # a clean checkout of the target
PYTHONPATH=tools/release/src uv run --project ci --locked python -m cap_release rollback --plan --checkout ../deploy-<commit>
PYTHONPATH=tools/release/src uv run --project ci --locked python -m cap_release rollback --checkout ../deploy-<commit>
```

- The target is the newest release whose latest record in this environment is SUCCEEDED and that
  was not rolled back from since; `--to REL-…` picks another known-good one. `--plan` checks and
  changes nothing.
- The tool may be newer than the target: `--checkout` is the host checkout at the target commit
  (Compose files, migrations, `stack.sh`). Preflight is the deploy's own plus a schema check, with
  `CAP_MIGRATION_DSN` and `CAP_RUNTIME_ROLE` as for a deploy.
- The schema is never reverted. Allowed: `SAME_SCHEMA`, or newer migrations that the replaced
  release declares expand-only in `release/migration_compatibility.json`. Anything else (`UNSAFE`,
  `UNKNOWN`) is refused before any rollout: that environment needs a restore (WP-DR).
- For a measured run (NFR-REC-005) add `--cgroup-parent cap-eval-16g.slice`: every service of the
  composition then runs inside HP-AILAB-01's 16 GiB envelope (check it first with
  `python3 tools/profiles/profiles.py envelope HP-AILAB-01`).
- The record has `operation: ROLLBACK` and `duration_seconds` from the decision (command start) to
  the last stage. Roll forward again with an ordinary `deploy` of the newer manifest.

## EnvironmentManifest (WP-PLAT-005, ADR-0016)

A SUCCEEDED deployment, a deploy's own rollback or a SUCCEEDED `rollback` writes
`$CAP_RELEASE_STATE_DIR/environments/<environment>.json`
(`cap.environment-manifest/v1`): the desired release, the image each running
Compose service is configured with, drift, health and the release's version
identities. `python -m cap_release environment [--environment evaluation
--environment-class EVALUATION --hardware-profile HP-AILAB-01] [--save]`
rebuilds it from the live host and exits 1 when the host drifts from the last
SUCCEEDED release. Pass `--environment-class` and `--hardware-profile` to
`deploy` and `rollback` for an EVALUATION or DEMO environment. Formal experiment runs refuse an
EnvironmentManifest that drifts, is not HEALTHY, is not EVALUATION/DEMO, runs
another HardwareProfile, or names a release whose commit is not the clean code
being run.

## Operating notes

- The preflight asks GitHub for `ci-gate` through `gh`, which needs a writable cache directory.
  If `/tmp/gh-cli-cache` belongs to another user, run with `TMPDIR=$HOME/.cache/tmp`. An unreadable
  check is recorded as `ci-gate could not be read ... <reason>` and nothing is deployed; an absent
  check is recorded as `missing`.

## Decisions taken here

- **OD-CICD-01 (02): serialization of ReleaseManifest and DeploymentRecord.** Both are
  JSON documents validated by a JSON Schema shipped with the tool; a manifest is
  fingerprinted by the SHA-256 of its canonical (sorted-key, compact) JSON and a record
  names that fingerprint. 02 leaves JSON schema, a database table or another form to the
  implementation. No ADR is required: 02 makes the representation an implementation-time
  choice, and it meets none of the mandatory ADR triggers of `docs/adr/README.md` (no
  boundary, ownership, authority, persistence-technology, event-backbone, trust-boundary or
  deployment-topology change; a format choice behind the fixed conceptual field lists).
  This section is the decision record. A later change that makes these records a canonical
  persistence surface (for example a database table) would be such a trigger.
- **Identities without a producer are explicit.** Model, workflow, prompt/tool/routing,
  knowledge-index and configuration-schema versions, and the database schema target
  (until `manufacturing-core` is a release image), are `NOT_YET_PRODUCED` with a reason, never
  null and never invented.
- **The tag is a name.** Images are also tagged `sha-<commit>` for people; deployment uses
  the digest only.

## Not here

- Application deployable images: none has a Dockerfile yet; each joins `images.json` with its
  own work package.
- Reverting a schema: migrations are forward only.
- Deployment from GitHub Actions: it needs a self-hosted runner on the Integration host
  (DN-PLAT-RUNNER); until then `deploy` runs as a command on the host.
- Integrated acceptance (TEST-PLAT-CD, INSP-DEP-HOST) and NFR-DEP-003's measurement over
  formal deployments.
