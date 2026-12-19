# DispatchLot runtime bindings and authorization decision

Date: 2026-12-17
Work packages: WP-AUTO-004 / WP-SEC-003
Decision record: `09_change/CHG-086.yaml`

## Authorized identity binding

The project owner authorized this exact tuple for `DispatchLot@v1` under the
existing `ROUTINE_ACTIVE_VALIDATED_SCHEDULE` L2 policy:

- issuer: `http://keycloak:8080/realms/cap-platform`
- client ID and `azp`: `cap-automation-dispatch`
- audience: `manufacturing-core`
- token scope: `core:lot:dispatch`
- Core permission: `core.lot.dispatch`
- command: `DispatchLot@v1` only

The issuer equals the fixed service issuer in `cap_demo_runtime.service_auth`;
Core startup rejects any issuer, JWKS URL, or audience that differs from the
canonical Keycloak binding. The Keycloak service-client declaration assigns the
dispatch audience and exact optional scope only to `cap-automation-dispatch`.
Core maps that verified client and scope to `core.lot.dispatch` only after the
typed request validates as `DispatchLot`. No permission header or caller-provided
authority is consumed.

## Verification completed

- Real isolated Keycloak client-credentials tests: 9 passed. They verify the
  exact DispatchLot scope, reject the Twin and unrelated clients for that scope,
  reject missing scope/audience and wrong issuer, and exercise the actual token
  provider against the running Keycloak endpoint.
- Core authorization and identity unit tests pass, including denial before
  dispatch effects for missing, wrong-client, and wrong-scope credentials.
- `DispatchLot` remains UNCLASSIFIED/DENIED by default. The policy permits only
  the named L2 variant after its deterministic gates pass.

## Runtime facts still required before a positive command

No trusted `PolicyContextPort` adapter yet binds the authenticated actor,
currently active and independently validated schedule provenance, exact world
and revisions, Core lifecycle/execution/holds/route facts, Simulator resource
state, and canonical idempotency into one revalidated dispatch decision. The
current scheduling snapshot exposes a current schedule version but does not
prove active/validated schedule provenance. Those facts remain unavailable, so
dispatch must stay denied until the canonical producer boundary is implemented
and the full positive/negative authenticated command path is verified.

The exact service identity grant does not waive world, revision, lifecycle,
hold, route, resource, approval, policy, authentication, or idempotency checks.
No AI principal, wildcard scope, additional command permission, or caller-supplied
authority is authorized. This record does not claim WP-AUTO-004 or WP-SEC-003
DONE.
