"""WP-SEC-001 — bring the platform realm's browser client up to its definition.

`--import-realm` creates the realm only when it does not exist yet, so a host whose
realm predates a new browser origin (the TLS ingress) would keep refusing that
callback. This adds the redirect URIs and web origins the realm definition in
compose.yaml declares for `command-center-web` and are missing on the live client,
and creates declared realm roles (the 02 personas) the live realm lacks.
It only adds: entries another exposure added (Tailscale) are kept, nothing is
removed, and no other client or realm setting is touched. The result is read back.

    docker compose ... config --format json | python3 keycloak_clients.py

The rendered definition comes on stdin and is never written to disk (it can carry
values from env files).

Environment: CAP_KEYCLOAK_PORT, CAP_KEYCLOAK_ADMIN_PASSWORD (admin user cap-admin).
Exit 0 when the live client covers the definition, 1 otherwise. Tokens and the
password are never printed.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

REALM = "cap-platform"
CLIENT_ID = "command-center-web"


class ReconcileError(Exception):
    pass


def declared(compose: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Redirect URIs and web origins of the browser client in the realm definition."""
    realm = json.loads(compose["configs"]["keycloak-platform-realm"]["content"])
    clients = [c for c in realm["clients"] if c["clientId"] == CLIENT_ID]
    if len(clients) != 1:
        raise ReconcileError(f"realm definition has {len(clients)} {CLIENT_ID} clients")
    return list(clients[0]["redirectUris"]), list(clients[0]["webOrigins"])


def missing(
    client: dict[str, Any], redirects: list[str], origins: list[str]
) -> list[str]:
    have_redirects = client.get("redirectUris")
    have_origins = client.get("webOrigins")
    if not isinstance(have_redirects, list) or not isinstance(have_origins, list):
        raise ReconcileError("live client has invalid redirect/origin fields")
    return [r for r in redirects if r not in have_redirects] + [
        o for o in origins if o not in have_origins
    ]


def merged(
    client: dict[str, Any], redirects: list[str], origins: list[str]
) -> dict[str, Any]:
    """The live client with the declared entries appended; nothing is removed."""
    return {
        **client,
        "redirectUris": list(dict.fromkeys([*client["redirectUris"], *redirects])),
        "webOrigins": list(dict.fromkeys([*client["webOrigins"], *origins])),
    }


def _call(
    url: str,
    *,
    method: str = "GET",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    request = urllib.request.Request(
        url, data=body, method=method, headers=headers or {}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read()
    except (urllib.error.URLError, OSError) as error:
        raise ReconcileError(
            f"{method} {urllib.parse.urlsplit(url).path} failed: "
            f"{getattr(error, 'code', type(error).__name__)}"
        ) from None
    return json.loads(raw) if raw else None


def _auth(base: str, password: str) -> dict[str, str]:
    token = _call(
        f"{base}/realms/master/protocol/openid-connect/token",
        method="POST",
        body=urllib.parse.urlencode(
            {
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": "cap-admin",
                "password": password,
            }
        ).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )["access_token"]
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def reconcile(
    base: str, password: str, redirects: list[str], origins: list[str]
) -> str:
    auth = _auth(base, password)
    found = _call(
        f"{base}/admin/realms/{REALM}/clients?clientId={CLIENT_ID}", headers=auth
    )
    if not isinstance(found, list) or len(found) != 1:
        raise ReconcileError(f"live realm has no unique {CLIENT_ID} client")
    client = found[0]
    if not missing(client, redirects, origins):
        return "unchanged"
    _call(
        f"{base}/admin/realms/{REALM}/clients/{client['id']}",
        method="PUT",
        body=json.dumps(merged(client, redirects, origins)).encode(),
        headers=auth,
    )
    readback = _call(
        f"{base}/admin/realms/{REALM}/clients/{client['id']}", headers=auth
    )
    if missing(readback, redirects, origins):
        raise ReconcileError("read-back does not contain the declared entries")
    return "updated"


def declared_roles(compose: dict[str, Any]) -> list[dict[str, str]]:
    """Realm roles of the realm definition (name and description only)."""
    realm = json.loads(compose["configs"]["keycloak-platform-realm"]["content"])
    roles = [
        {"name": role["name"], "description": role.get("description", "")}
        for role in realm["roles"]["realm"]
    ]
    if len({role["name"] for role in roles}) != len(roles):
        raise ReconcileError("realm definition declares a role twice")
    return roles


def reconcile_roles(base: str, password: str, roles: list[dict[str, str]]) -> str:
    """Create declared realm roles the live realm lacks; existing roles are untouched."""
    auth = _auth(base, password)
    url = f"{base}/admin/realms/{REALM}/roles"

    def live() -> set[str]:
        found = _call(url, headers=auth)
        if not isinstance(found, list):
            raise ReconcileError("live realm roles are unreadable")
        return {str(r["name"]) for r in found if isinstance(r, dict) and r.get("name")}

    absent = [role for role in roles if role["name"] not in live()]
    for role in absent:
        _call(url, method="POST", body=json.dumps(role).encode(), headers=auth)
    if absent and any(role["name"] not in live() for role in roles):
        raise ReconcileError("read-back does not contain the declared roles")
    return f"{len(absent)} added" if absent else "unchanged"


def main() -> int:
    try:
        compose = json.load(sys.stdin)
        redirects, origins = declared(compose)
        roles = declared_roles(compose)
        base = f"http://127.0.0.1:{os.environ['CAP_KEYCLOAK_PORT']}"
        password = os.environ["CAP_KEYCLOAK_ADMIN_PASSWORD"]
        result = reconcile(base, password, redirects, origins)
        role_result = reconcile_roles(base, password, roles)
    except (ReconcileError, KeyError, ValueError) as error:
        print(f"ERROR: {REALM} realm not reconciled: {error}", file=sys.stderr)
        return 1
    print(f"keycloak client {CLIENT_ID}: {result}; realm roles: {role_result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
