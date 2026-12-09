# WP-CICD-003 post-merge technical DoD assessment

Accountable owner: Yavuz Gümüş

Assessment basis: merged WP-CICD-003 PR #194 (merge `088a96bbff80d2f331094b06a14667496b4ab6a0`,
reconciled to MERGED by the audited `cap-plane-reconcile`), run evidence PR #197, and the
required workflows on main `c2dec06acea67e09440ebe45a890044aa4b65089`, whose CI run executed
the REAL PostgreSQL migration-stage tests.

Scope under CHG-081: the WP card selects DOD-WP-01, 02, 03, 04, 06, 07 and 12, with the
TEST-DEP-MIGRATION family at INTEGRATION. This assessment closes the migration stage, its
status surface and its halt semantics, and the INTEGRATION acceptance of the stage through the
WP-CICD-002 deploy runs (PR #324). It does not claim the NFR-DEP-004 measurement over release
deployments (`observed` stays null); that remains at the release gate.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The three declared deliverables exist: the migration stage of the deploy path (pre-check, apply through the Core tooling, post-check), the read-only status surface `python -m cap_release migration-status`, and the halt semantics (diverged or unreadable ledger halts before apply, a failed apply halts before rollout, the schema is never reverted). NFR-DEP-004 has a concrete REALIZED_BY; nothing is `TBD_BY_IMPLEMENTATION`. `repo:tools/release/src/cap_release/migrations.py` `repo:tools/release/src/cap_release/deploy.py` `repo:tools/release/src/cap_release/__main__.py` `repo:release/README.md` |
| DOD-WP-02 | PASS | NFR-DEP-004 carries REALIZED_BY, VERIFIED_BY (TEST-DEP-MIGRATION, TEST-CICD-003-001/002) and EXECUTED_AS RUN-CICD-003-DEV-001 in 03 section 17 and the seeded registry. Coverage and planning stay EVIDENCE_PENDING and the evidence state is EVIDENCE_PENDING; no EvidenceID is invented. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required workflows succeeded on main `c2dec06acea67e09440ebe45a890044aa4b65089`: ci run 47830861245 (aggregate ci-gate success; its t1-integration step "Migration stage tests (REAL PostgreSQL, WP-CICD-003)" passed 7 tests), projectctl-full-regression run 47830861419 and release run 47830861547. The flaky-test registry is empty, so no quarantine masks this package. `run:47830861245` `run:47830861419` `run:47830861547` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | Failure paths are tested, not only the happy path. Unit (TEST-CICD-003-001): diverged ledger, unreadable database, failed apply with the stopping point reported, a first apply that fails, a post-check that is not at target, a target that is not the checkout head, an undeclared migration set, missing operator identity (fails closed) and a connection string never surfaced. REAL PostgreSQL (TEST-CICD-003-002): tampered ledger halts before apply, unreadable database never prints the password, a migration identity without the bootstrap privilege fails and leaves nothing. The shared-host run repeated the divergence and wrong-password halts. `repo:tools/release/tests/test_migrations.py` `repo:tools/release/tests/test_migrations_real.py` `repo:evidence/WP-CICD-003/RUN-CICD-003-DEV-001/record.json` |
| DOD-WP-06 | PASS | The stage is part of the deploy command, not a long-running service. Its observable surfaces are the migrate stage result and detail in every DeploymentRecord, and `migration-status`, which reports component, head, state, applied and pending versions with a meaningful exit code (0 current, 1 pending, 2 diverged or unreadable). NFR-DEP-004 needs no further metric than this inspectable status. `repo:tools/release/src/cap_release/__main__.py` `repo:tools/release/src/cap_release/schemas/deployment-record.schema.json` `repo:evidence/WP-CICD-003/RUN-CICD-003-DEV-001/status-current.txt` |
| DOD-WP-07 | PASS | The operator guide documents the migration stage, the operator-supplied `CAP_MIGRATION_DSN` and `CAP_RUNTIME_ROLE`, the status surface and the forward-only rule (Expand, Migrate, Contract). No new architecture decision was taken: the persistence and tooling decisions are ADR-0002 and WP-CORE-007. `repo:release/README.md` `repo:evidence/WP-CICD-003/README.md` `repo:docs/adr/0002-postgresql-canonical-operational-store.md` |
| DOD-WP-12 | PASS | The disposable PostgreSQL and its generated roles are identified only as DEV and CI test acceptance. RUN-CICD-003-DEV-001 is labelled a DEV run on a disposable database and is not presented as the INTEGRATION acceptance or the NFR-DEP-004 measurement. `repo:evidence/WP-CICD-003/README.md` `repo:evidence/WP-CICD-003/RUN-CICD-003-DEV-001/record.json` |
| TEST-DEP-MIGRATION | PASS | INTEGRATION (EV-L3, shared host), the formal deploy path with the operator's `cap_migrator` identity: RUN-CICD-002-INT-002 deployed release `REL-66272f5c5474-47844558405`, whose manifest binds `manufacturing-core:0007_lot_lineage`, onto an empty database; the migrate stage applied 0001_domain…0007_lot_lineage through the Core tooling and `migration-status` went from EMPTY (7 pending) to CURRENT. The run then FAILED at rollout under host disk saturation, which is not a migration failure, and is kept. RUN-CICD-002-INT-003 redeployed the release on that database: migrate verified 0007 with nothing to apply, and every stage PASSED. CI: TEST-CICD-003-001/002, REAL PostgreSQL. `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-002/deploy.record.json` `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-002/migration-status-before.txt` `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-002/migration-status-after.txt` `repo:evidence/WP-CICD-002/RUN-CICD-002-INT-003/deploy.record.json` `repo:tools/release/tests/test_migrations_real.py` |

## Remaining acceptance

The earlier version of this assessment placed the INTEGRATION deployment of a release that
binds a schema target outside this package. That was wrong: TEST-DEP-MIGRATION at INTEGRATION
is this package's own acceptance (correction comment on PR #312). It is now executed through
RUN-CICD-002-INT-002 and INT-003 (row above). Still not claimed and not hidden: the NFR-DEP-004
measurement over release deployments, which stays with the release gate.

## Lifecycle note

PR #194 was merged with a merge commit instead of a squash. The MERGED state was recorded
through the audited `cap-plane-reconcile` with the owner assessment on the PR
(comment 6474712697); main was not rewritten.
