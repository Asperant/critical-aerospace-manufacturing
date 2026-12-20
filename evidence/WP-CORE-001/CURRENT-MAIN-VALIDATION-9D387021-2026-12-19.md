# WP-CORE-001 current-main validation — 9d387021 (2026-12-19)

- Canonical owner/scope: Asrın Dündar; `projectctl startability WP-CORE-001`: STARTABLE.
- Exact source main: `9d38702132edc2aaf277d6aff3f38f4290394c9a`; implementation PR #264 merge `a5d1919efa1fc07baa9abee48e87ed9852f48d76`.
- `ci` run 50531366611 passed. Core pure domain/query-contract tests passed; Core real PostgreSQL 18 migration/persistence passed 138 tests; Core outbox-to-durable-Twin integration passed 2 tests against PostgreSQL and JetStream.
- Current-main `projectctl-full-regression` 50531366503 and `release` 50531366591 passed on the same exact SHA.
- Exact-main trace validation passed TL-01..12 with no findings; strict trace drift reported no drift. Requirement evidence states were not promoted.
- DOD-WP-05 remains pending: no canonical BFF-to-Core HTTP contract, route or service-auth mapping is available under CHG-035; no real BFF/Core exchange or no-fixture F0 acceptance is claimed.
