# MANUFACTURING_OPERATIONS IAM role readback — 2026-12-19

The canonical realm definition on main declares the exact
`MANUFACTURING_OPERATIONS` role for CHG-093. It is a separate realm role and is
not inferred from `ops-manager` or another persona.

The supported add-only `keycloak_clients.py` role reconciliation ran against the
isolated S7 Keycloak container at host port 58086 using that project's generated
admin credential. It added the roles missing from that isolated realm and
verified the complete declared role set by reading it back. The tool reported
`9 added`; no client scopes, service permissions, or users were modified.

The isolated realm now contains `MANUFACTURING_OPERATIONS`. It has no assigned
human user in this environment. Therefore this verifies the canonical role
mapping only; it does not establish an authenticated approver, distinct
proposer/approver identities, or a positive L3 approval. Schedule activation
must remain denied until an authorized human account is assigned that exact
role and the bound approval path is verified.

This readback used an isolated local Compose realm, not a production or shared
acceptance IAM environment. No credentials or tokens are included here.
