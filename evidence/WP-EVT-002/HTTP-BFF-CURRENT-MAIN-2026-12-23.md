# HTTP/BFF correlation propagation attempt — 2026-12-23

## Source and local verification

- Source revision: `941fcf106bcb4f43182dcfadf34b128492edd63f`.
- The existing BFF adapter is `services/operations-bff/src/operations_bff/core_order_query.py`. It sends the existing Core context version, correlation ID, W3C `traceparent`, UTC source timestamp, and optional causation ID. It validates the returned context against the bound request and Core processing timestamp; no new route, header, or payload contract was introduced here.
- Focused transport/context/route tests: `uv run --project ci --locked pytest services/operations-bff/tests/test_core_order_query.py services/operations-bff/tests/test_core_query_route.py services/operations-bff/tests/test_backend_context.py -q` — **31 passed**.
- Envelope suite: `uv run --project ci --locked pytest ci/tests/test_event_envelope.py -q` — **181 passed**.

## Live attempt and blocker

The live test `test_operations_bff_transport_queries_live_core_with_bound_context` was attempted against the local platform profile. Its Keycloak token request returned HTTP 401 before a Core query was made. Separately, the standard Keycloak service-client reconciler was unable to obtain its admin token because the persistent `master` realm rejected the stored `cap-admin` credential (`invalid_user_credentials`). No admin credential reset or direct grant mutation was performed.

These observations establish that current local runtime credentials are not accepted. They do not establish that the BFF service-client secret mismatch is caused by the rejected administrator login, and they do not provide live propagation acceptance. The existing adapter's local binding tests pass; live authenticated propagation remains unverified until the established platform credential recovery path restores valid runtime credentials.

## Acceptance boundary

This is a failed runtime attempt and blocker record, not a passing integration run. Temporal propagation, persisted real-time evidence, broader downstream adoption, cross-world integrated scenarios, and full WP-EVT-002 acceptance remain pending.
