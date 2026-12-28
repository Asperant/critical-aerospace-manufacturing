# WP-CORE-008 post-merge runtime verification

Revision under validation: merge commit `453eaeeb1c477f988870b7ca611982b30815c500`.
The isolated Compose project was `cap-s7-acceptance-20261218`; every service
container and network was scoped to that exact Compose project. Its real services
included PostgreSQL, NATS, Keycloak, Core, Simulator producer, Twin, BFF and UI.

A post-merge Playwright run used the real Keycloak login and existing runtime
state. It passed `GET /v1/facility-state` with HTTP 200 and FRESH freshness, and
verified the expected lot, hold, quality event and blocked dispatch rendering.
The suite did not replace runtime data or weaken assertions. Its machine result
is in `browser-result.json`; screenshot SHA-256 is
`3997315e2de32bc92a4a47bc5cf13ae78b7a12c84cf735243e529e4bc2ca8f90`.

The authenticated STALE browser acceptance and recovery sequence remain in
[`S7-RUNTIME-2026-12-18`](../S7-RUNTIME-2026-12-18/README.md). The live BFF image
in this post-merge run has manifest digest
`sha256:57f7b06a089db25c4cb645fdaba2482bb8ef41ed9b332b5710497c721ec5df28`,
matching the stale/recovery image digest recorded there.

The evidence proves the tested integration behavior only. It does not claim
positive DispatchLot authorization; this test intentionally verifies denial
under the active material hold. WP dependencies remain at their canonical
readiness states pending their own acceptance evidence.
