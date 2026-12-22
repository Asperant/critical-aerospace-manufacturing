# WP-CORE-005 MaterialHoldReleased local verification

Date: 2026-12-10
Branch: `wp/WP-CORE-005-release-hold-event-7621e77`
Initial base: `7621e77`; rebased onto current main `aeebb0e` before PR creation

## Completed implementation slice

- Added the `core.material-hold-released.v1` payload, fixture, registry declaration and producer-authority binding.
- Core now creates the release event after the hold row mutation and inserts it through the existing command transaction/outbox path.
- Added an additive outbox migration for the new event type and its payload bindings.
- Twin clears only the matching hold ID/reason. A mismatch raises a projection gap and marks freshness stale; lifecycle and execution remain unchanged.
- The current command boundary has no trusted actor identity, so `actor_id` is explicitly null. No caller-supplied identity is used.

## Local verification

- Contract registry, domain-event boundary, Core event model and Twin projector tests: **134 passed**.
- Manufacturing Core suite: **485 passed, 129 integration tests deselected**.
- Pyright on changed Core/Twin modules and the integration test: **0 errors, 0 warnings**.
- Ruff check and format check: **passed**.
- `projectctl validate`: **PASS**.
- `git diff --check`: **PASS**.

The PostgreSQL 18/NATS/Twin integration path is encoded in
`ci/integration/test_core_outbox_twin.py` but was not executed locally because
`CI_PG_DSN`, `OUTBOX_TWIN_TEST_DISPOSABLE` and `CI_NATS_URL` are unset. Required
CI integration evidence is still outstanding; this file does not claim WP-DONE.
