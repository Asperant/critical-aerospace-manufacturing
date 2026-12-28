# WP-CORE-009 current-main validation — 9d387021 (2026-12-19)

- Canonical context and `projectctl startability WP-CORE-009`: `STARTABLE`; DEP-018 `READY` at `HARD/START`, DEP-019 `NOT_READY` at `HARD/INTEGRATION`.
- Exact remote main tested: `9d38702132edc2aaf277d6aff3f38f4290394c9a`; technical closure PR #146 merge `84bebc4d925e0c0c093edeb980195d0b37de4721`.
- Current-main `ci` run 50531366611 passed. Its real PostgreSQL 18 persistence step ran 138 tests; the Core-to-durable-Twin outbox integration ran 2 tests against PostgreSQL and NATS JetStream.
- Current-main `projectctl-full-regression` 50531366503 and `release` 50531366591 passed on the same exact SHA.
- `mfgctl trace validate --json`: PASS, no findings across TL-01–TL-12. `mfgctl trace drift --strict`: no drift.
- Trace disposition remains `EVIDENCE_PENDING` for FR-CORE-003. DEP-019 integration, AV-SCEN-01 and E2E-01 remain pending.
