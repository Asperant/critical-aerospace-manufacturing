# DispatchLot runtime bindings and authorization decision

Date: 2026-12-17  
Work package: WP-AUTO-004 / WP-SEC-003  
Status: unresolved; DispatchLot runtime remains denied

## Current implementation boundary

CHG-086 and the ActionCatalog entry permit classification of exactly
`DispatchLot@v1`. The runtime still has no trusted `PolicyContextPort` adapter
that assembles authenticated actor, active validated schedule, exact schedule
revision, lot revision and lifecycle/execution state, holds, route operation,
resource eligibility, deterministic policy facts, and idempotency from their
canonical sources. Missing values must remain unavailable/denied. The adapter
must not accept caller-supplied permission or eligibility flags.

Core enforces the exact command permission `core.lot.dispatch`; this remains the
canonical command guard. No Automation service client or token-to-permission
binding for dispatch was found in the current runtime configuration.

## Proposed least-privilege binding, not applied

- Service principal/client ID: `cap-automation-dispatch`.
- Intended audience: `manufacturing-core`.
- Exact token scope: `core:lot:dispatch`.
- Proposed server-side mapping: that scope, from that client only, authorizes
  exactly Core permission `core.lot.dispatch` for `DispatchLot@v1`.
- No wildcard scope, caller-selected permission, other Core command permission,
  AI principal, or demo-user grant.

This is a proposal for a single-purpose service identity and an exact
scope-to-permission mapping. It does not create the client, issue credentials,
change Keycloak configuration, or confer authority.

## Unresolved project-owner decision

Authorize or reject the exact tuple
`(client=cap-automation-dispatch, audience=manufacturing-core,
scope=core:lot:dispatch, Core permission=core.lot.dispatch,
command=DispatchLot@v1)`. If approved, the authority decision must identify the
trusted identity issuer and exact permitted client/scope claims. Until then,
Core must not map a token claim to `core.lot.dispatch`, and DispatchLot remains
denied. Even after approval, the missing canonical fact adapters and positive
and negative authenticated acceptance must be implemented and verified before
any runtime permit or WP-DONE claim.

## Validation boundary

This campaign adds the ActionCatalog binding and its policy tests only. It does
not claim authenticated DispatchLot execution, AV-SCEN-03/04 acceptance, or
WP-AUTO-004/WP-SEC-003 DONE. No policy context flags or production data were
fabricated.
