# WP-CORE-001 current-main PostgreSQL query verification — 2026-12-08

Source main: `a0e2bd713f1d0dc62f3176c60dac19547d3d8d3c`.

The exact-main focused run is recorded in
`evidence/WP-CORE-001/RUN-CORE-001-CURRENT-MAIN-A0E2BD7-20261208.json`.

Using the repository-locked CI environment and an isolated PostgreSQL 18.6
container, the HTTP-context tests and Core persistence query round-trip tests
passed: **17 passed in 8.24s**. Normal and reentrant order-query fixtures were
persisted and read through `CoreRepository`; the runtime transaction was
read-only. Missing-order rejection and the trusted-context binding tests were
also exercised. The database, generated test roles, and container were removed
after the run.

This verifies the internal context-to-Core-query binding against real
PostgreSQL. It does not add or verify an HTTP route, authenticate raw HTTP input,
or establish BFF-to-Core transport. The fixture payloads are synthetic
engineering inputs. DOD-WP-05 remains pending for the separately required
cross-service and F0/E2E-01 acceptance; no DONE claim is made.

The exact-main CI, projectctl full-regression, and release workflows passed as
recorded in the run record. The CI integration tier skipped under its
changed-path gate; the focused real-PostgreSQL tests above were run separately.
