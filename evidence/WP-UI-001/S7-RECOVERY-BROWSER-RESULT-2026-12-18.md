# S7 live browser verification attempt

Date: 2026-12-18
Work package: WP-UI-001 / WP-TWIN-003
Runtime: isolated Compose project `cap-s7-facility-complete`; PostgreSQL,
NATS JetStream, Keycloak, Core, Simulator producer, Twin, BFF, and UI passed
preflight.

The first browser attempt used `127.0.0.1` and did not reach the Keycloak login
form because the configured local OIDC redirect uses `localhost`. The retry used
`http://localhost:49080`: Keycloak login succeeded, the authenticated demo
physical-state request returned successfully, the browser received a
Twin-backed facility-state response with `FRESH` freshness, and the target lot
was visible in its normal state.

The test then failed at the existing assertion that the demo page show
“Nothing needs attention in the reported sources.” This reused stack contained
existing attention data. The browser acceptance is therefore not recorded as a
pass; no screenshot or final acceptance artifact was produced. The browser test
was not weakened and no fixture data was introduced.
