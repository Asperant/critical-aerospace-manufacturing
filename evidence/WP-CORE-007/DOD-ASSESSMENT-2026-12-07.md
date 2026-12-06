# WP-CORE-007 post-merge technical DoD assessment

Accountable owner: Asrın Dündar

Assessment basis: merged WP-CORE-007 PR #262 at head
`3534a42670cde25c7c86300ca5d7783130d270a9`, main merge SHA
`3888eeaabcf476afbbf641b4550a64752e104845`, exact-main CI, and the focused
real PostgreSQL role-matrix acceptance records.

This assessment closes the Asrın-owned migration and role-matrix implementation
slice. It does not claim deployed Core/Twin/Automation/AI service identities,
full TEST-SEC-SVCID acceptance, or DEP-007 shared-host integration readiness.
Those remain external integration acceptance conditions; no identities are
invented to satisfy them.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The versioned migration runner, checksum/status ledger, credential-free four-schema role bindings and status surface exist. The real PostgreSQL test exercises the four schema bindings and their restricted runtime permissions. `repo:services/manufacturing-core/src/manufacturing_core/migrate.py` `repo:services/manufacturing-core/src/manufacturing_core/role_matrix.py` `repo:services/manufacturing-core/src/manufacturing_core/role_matrix.json` `repo:services/manufacturing-core/tests/persistence/test_role_matrix_integration.py` `repo:services/manufacturing-core/README.md` |
| DOD-WP-02 | PASS | PR #262 records the concrete WP-CORE-007 role-matrix acceptance asset in RTM §19.17 and regenerates the trace seed. Trace validation passes at the exact main revision; FR-CORE-013 and NFR-DEP-004 evidence remain pending rather than promoted. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/requirements.csv` `run:47702808646` `pr:262` |
| DOD-WP-03 | PASS | Required workflows succeeded on exact main SHA `3888eeaabcf476afbbf641b4550a64752e104845`: CI run 47702808646, projectctl-full-regression run 47702808437, and release run 47702809157. The CI run's real PostgreSQL migration/persistence step passed and the aggregate ci-gate succeeded. `run:47702808646` `run:47702808437` `run:47702809157` |
| DOD-WP-04 | PASS | Against real PostgreSQL 18.6, all four runtime identities can SELECT/INSERT only within their own schema; UPDATE and each foreign-schema SELECT/INSERT are denied. The existing Core persistence tests also exercise restricted runtime and cross-schema write rejection. `repo:evidence/WP-CORE-007/RUN-CORE-007-ROLE-MATRIX-20261207-001.json` `repo:services/manufacturing-core/tests/persistence/test_role_matrix_integration.py` `repo:services/manufacturing-core/tests/persistence/test_persistence.py` |
| DOD-WP-06 | PASS | Core provides a read-access health surface, structured correlation-aware outcomes and duration telemetry; WP-CORE-007 adds no separate NFR metric beyond inspectable migration status. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/README.md` |
| DOD-WP-07 | PASS | The operator README documents explicit migration/runtime configuration, migration status, role restrictions, real integration-test invocation and readiness limits. The PostgreSQL architecture decision is recorded in ADR-0002. `repo:services/manufacturing-core/README.md` `repo:docs/adr/0002-postgresql-canonical-operational-store.md` |
| DOD-WP-12 | PASS | The disposable database and generated test identities are identified only as test acceptance. They are not represented as factory observations, deployed identities, milestone evidence or final research results. `repo:evidence/WP-CORE-007/RUN-CORE-007-ROLE-MATRIX-20261207-001.json` `repo:services/manufacturing-core/tests/persistence/test_role_matrix_integration.py` |

## Remaining acceptance

The per-service role contract is verified with generated disposable identities,
but those identities do not establish the declared deployed service identity
bindings or anonymous mutation rejection required by full TEST-SEC-SVCID.
DEP-007 remains HARD/INTEGRATION/INTEGRATION_READY and NOT_READY. The trace
therefore remains EVIDENCE_PENDING and this DoD assessment does not authorize a
DONE lifecycle transition. Owner-executable role-matrix implementation is
complete; external integration acceptance remains pending.
