# CHG-126 Core lifecycle reader provisioning and auth check — 2026-12-23

## Provisioning

- Target: existing `cap-demo` Keycloak realm `cap-platform`, reached at the established host port 28090.
- Reconciled only the declared `core:simulator-history-lifecycle:read` scope and `cap-simulator-history-core-lifecycle-reader` client using `infra/compose/keycloak_service_clients.py`'s standard reconciliation/read-back functions.
- Read-back confirmed the client, exact `manufacturing-core` audience mapper, service-account-only flags, and the exact optional capability grant. No other client or identity was mutated.
- A client-credentials token requested with the exact scope verified as the dedicated client, `manufacturing-core` audience, and sole expected scope. Requesting an unassigned scope returned HTTP 400.
- The separate reader credential and exact service bindings are stored in mode-0600 files under `/home/asrin/.local/state/cap-demo/`; the secret value is not included here.

## Authenticated route boundary

The current-source Core API was exercised in-process against the same live Keycloak realm. The production service-token verifier validated real signed tokens using the realm's live JWKS; only the JWKS network address was mapped from the canonical Compose hostname to its host-published address for this local harness.

- Exact-scope token + intentionally empty body: HTTP 422 after authentication, at contract validation.
- No Authorization header: HTTP 401.
- Valid token without the required capability scope: HTTP 403.

This proves the current-source authenticated route boundary and negative authorization behavior without making a database query or inventing a valid production dispatch binding.

## Remaining deployed-runtime check

The two already-running Core containers on this host predate the merged CHG-126 route and returned HTTP 404 at the new path. They were not restarted. The refreshed `stack.sh` state binding now includes the dedicated reader in Core's exact allowed-client list and places its separate client credential only in the Simulator producer/history consumer environment. A current-source deployed Core route check remains for post-merge integration CI; this artifact does not claim a successful live Core process query or WP-DONE.

The separate `cap-platform` Keycloak realm still rejects its stored `cap-admin` credential. No administrator reset or direct grant mutation was attempted there.
