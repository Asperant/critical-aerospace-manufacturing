# WP-TWIN-002 local verification attempts — 2026-12-08

These host-local attempts are recorded for completeness and are not used to claim a pass. The validation basis is the successful exact-main GitHub Actions run recorded in `CI-RUNS-DB12084-20261208.json`.

- An initial focused invocation completed 44 unit tests, then six PostgreSQL integration cases failed during setup after the database connection closed.
- Later diagnostic attempts had invocation/setup mistakes (system Python without the required psycopg dependency; one invocation omitted `PYTHONPATH=ci:ci/scripts`, so the quarantine pytest plugin could not load).
- A later helper-managed PostgreSQL 18 / 16.4 startup exceeded its local 60-second startup timeout.
- No result from these local attempts is classified as a product assertion failure or a successful integration run. They are excluded from the pass basis. Isolated test containers were cleaned up; no shared demo or Plane services were touched.

The exact-main GitHub Actions run `48012406131` at `db12084c8ae15995b246ca09dc12c19aa6b7c3b8` passed the REAL PostgreSQL 18 / NATS JetStream integration and authenticated browser acceptance jobs used for this WP evidence.
