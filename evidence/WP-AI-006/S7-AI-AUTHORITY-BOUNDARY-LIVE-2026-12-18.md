# AI authority boundary live verification

Date: 2026-12-18
Work package: WP-AI-006
Branch: `integration/s7-facility-state-complete`

The isolated Compose project `cap-s7-facility-complete` was recovered using its
saved credentials and volumes. PostgreSQL, Keycloak, and Core were healthy. The
platform Keycloak service-client reconciler created `cap-ai-intelligence` with
no optional capability scopes and removed the default `email` and `profile`
scopes.

The real Keycloak-to-Core negative test passed (1 test). It requested
`core:lot:dispatch` using the AI principal and confirmed the capability was not
issued, then obtained an ordinary AI service token and submitted a
well-formed `DispatchLot@v1` request to Core. Core returned HTTP 403
`Core authorization denied`.

This verifies a negative authority boundary only. It does not grant AI any
capability and does not claim successful AI command execution.
