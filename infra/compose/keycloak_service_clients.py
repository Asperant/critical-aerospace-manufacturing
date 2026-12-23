"""WP-SEC-002 — bring the platform realm's service principals up to their declaration.

`service_clients.json` declares capability client scopes (each puts its name in the
token's ``scope`` claim and its resource service in ``aud``) and the confidential
service-account clients that may request them. The realm import cannot carry these
without replacing Keycloak's built-in client scopes, and an existing realm is never
re-imported, so they are reconciled through the admin API after the stack is healthy:

* a missing scope is created with its audience mapper; an existing one must carry
  exactly that audience mapper and ``include.in.token.scope``;
* a missing client is created (service account only: no browser, password or
  implicit flow); an existing one is brought to those flags and to the secret in
  the credentials environment;
* each client gets its declared scopes as optional scopes;
* a declared capability scope found on any other client fails closed (it is never
  silently removed from a client this file does not own).

Everything is read back. Secrets and tokens are never printed.

    python3 keycloak_service_clients.py [service_clients.json]

Environment: CAP_KEYCLOAK_PORT, CAP_KEYCLOAK_ADMIN_PASSWORD and every client's
``secret_env``. Exit 0 when the live realm matches, 1 otherwise.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
AUDIENCE_MAPPER = "oidc-audience-mapper"
SERVICE_FLAGS = {
    "enabled": True,
    "protocol": "openid-connect",
    "publicClient": False,
    "bearerOnly": False,
    "clientAuthenticatorType": "client-secret",
    "serviceAccountsEnabled": True,
    "standardFlowEnabled": False,
    "implicitFlowEnabled": False,
    "directAccessGrantsEnabled": False,
}


class ReconcileError(Exception):
    pass


Call = Callable[..., Any]


def load(path: Path) -> dict[str, Any]:
    declaration = json.loads(path.read_text(encoding="utf-8"))
    if declaration.get("schema") != "cap.keycloak-service-clients/v1":
        raise ReconcileError("unknown declaration schema")
    scopes = {s["name"] for s in declaration["scopes"]}
    if len(scopes) != len(declaration["scopes"]):
        raise ReconcileError("a scope is declared twice")
    for client in declaration["clients"]:
        unknown = set(client["optional_scopes"]) - scopes
        if unknown:
            raise ReconcileError(
                f"{client['client_id']} requests undeclared scopes {sorted(unknown)}"
            )
        excluded = set(client.get("excluded_default_scopes", []))
        if excluded & scopes:
            raise ReconcileError(
                f"{client['client_id']} excludes a declared capability scope"
            )
    clients_by_id = {client["client_id"]: client for client in declaration["clients"]}
    if len(clients_by_id) != len(declaration["clients"]):
        raise ReconcileError("a service client is declared twice")
    for client in declaration["clients"]:
        barrier = client.get("remove_optional_scopes_after_verified")
        if barrier is None:
            continue
        prerequisite = clients_by_id.get(str(barrier.get("client_id", "")))
        removals = set(barrier.get("scopes", []))
        if prerequisite is None or not removals:
            raise ReconcileError(
                f"{client['client_id']} has an invalid scope-removal barrier"
            )
        if not removals <= set(prerequisite["optional_scopes"]):
            raise ReconcileError(
                f"{client['client_id']} removal barrier is not granted to its verified client"
            )
        if removals & set(client["optional_scopes"]):
            raise ReconcileError(
                f"{client['client_id']} cannot remove a scope it still requests"
            )
    return declaration


def scope_body(scope: Mapping[str, str]) -> dict[str, Any]:
    return {
        "name": scope["name"],
        "description": scope["description"],
        "protocol": "openid-connect",
        "attributes": {
            "include.in.token.scope": "true",
            "display.on.consent.screen": "false",
        },
        "protocolMappers": [audience_mapper(scope["audience"])],
    }


def audience_mapper(audience: str) -> dict[str, Any]:
    return {
        "name": f"audience {audience}",
        "protocol": "openid-connect",
        "protocolMapper": AUDIENCE_MAPPER,
        "config": {
            "included.custom.audience": audience,
            "access.token.claim": "true",
            "id.token.claim": "false",
            "introspection.token.claim": "true",
        },
    }


def scope_problems(live: Mapping[str, Any], scope: Mapping[str, str]) -> list[str]:
    problems: list[str] = []
    if live.get("protocol") != "openid-connect":
        problems.append("protocol is not openid-connect")
    if (live.get("attributes") or {}).get("include.in.token.scope") != "true":
        problems.append("scope is not included in the token scope claim")
    audiences = [
        (m.get("config") or {}).get("included.custom.audience")
        for m in live.get("protocolMappers") or []
        if m.get("protocolMapper") == AUDIENCE_MAPPER
    ]
    if audiences != [scope["audience"]]:
        problems.append(f"audience mappers {audiences} != [{scope['audience']!r}]")
    return problems


def client_problems(live: Mapping[str, Any]) -> list[str]:
    return [
        f"{key} is {live.get(key)!r}"
        for key, value in SERVICE_FLAGS.items()
        if live.get(key) != value
    ]


class Realm:
    def __init__(self, base: str, realm: str, call: Call) -> None:
        self.base, self.realm, self.call = base, realm, call

    def url(self, path: str) -> str:
        return f"{self.base}/admin/realms/{self.realm}{path}"

    def scopes(self) -> dict[str, dict[str, Any]]:
        found = self.call(self.url("/client-scopes"))
        if not isinstance(found, list):
            raise ReconcileError("client scopes are unreadable")
        return {str(s["name"]): s for s in found if isinstance(s, dict)}

    def client(self, client_id: str) -> dict[str, Any] | None:
        query = urllib.parse.urlencode({"clientId": client_id})
        found = self.call(self.url(f"/clients?{query}"))
        if not isinstance(found, list) or len(found) > 1:
            raise ReconcileError(f"client {client_id} is ambiguous or unreadable")
        return found[0] if found else None

    def clients(self) -> list[dict[str, Any]]:
        found = self.call(self.url("/clients"))
        if not isinstance(found, list):
            raise ReconcileError("clients are unreadable")
        return [c for c in found if isinstance(c, dict)]

    def assigned(self, internal_id: str, kind: str) -> set[str]:
        found = self.call(self.url(f"/clients/{internal_id}/{kind}-client-scopes"))
        if not isinstance(found, list):
            raise ReconcileError("client scope assignments are unreadable")
        return {str(s["name"]) for s in found if isinstance(s, dict)}


def reconcile(
    realm: Realm, declaration: Mapping[str, Any], environ: Mapping[str, str]
) -> list[str]:
    changes: list[str] = []
    live_scopes = realm.scopes()
    for scope in declaration["scopes"]:
        if scope["name"] not in live_scopes:
            realm.call(
                realm.url("/client-scopes"), method="POST", body=scope_body(scope)
            )
            changes.append(f"scope {scope['name']} created")
    live_scopes = realm.scopes()
    for scope in declaration["scopes"]:
        live = live_scopes.get(scope["name"])
        if live is None:
            raise ReconcileError(f"scope {scope['name']} absent after creation")
        problems = scope_problems(live, scope)
        if problems:
            raise ReconcileError(f"scope {scope['name']}: {'; '.join(problems)}")

    owned = {c["client_id"] for c in declaration["clients"]}
    capability = {s["name"] for s in declaration["scopes"]}
    for other in realm.clients():
        if other.get("clientId") in owned:
            continue
        held = realm.assigned(str(other["id"]), "default") | realm.assigned(
            str(other["id"]), "optional"
        )
        if held & capability:
            raise ReconcileError(
                f"client {other.get('clientId')} holds capability scopes {sorted(held & capability)}"
            )

    for declared in declaration["clients"]:
        client_id = declared["client_id"]
        secret = environ.get(declared["secret_env"], "")
        if not secret:
            raise ReconcileError(f"{declared['secret_env']} is not set")
        live = realm.client(client_id)
        if live is None:
            body = {
                **SERVICE_FLAGS,
                "clientId": client_id,
                "name": declared["name"],
                "secret": secret,
                "redirectUris": [],
            }
            realm.call(realm.url("/clients"), method="POST", body=body)
            changes.append(f"client {client_id} created")
        else:
            current = realm.call(realm.url(f"/clients/{live['id']}/client-secret"))
            if (
                client_problems(live)
                or not isinstance(current, dict)
                or current.get("value") != secret
            ):
                realm.call(
                    realm.url(f"/clients/{live['id']}"),
                    method="PUT",
                    body={**live, **SERVICE_FLAGS, "secret": secret},
                )
                changes.append(f"client {client_id} updated")
        live = realm.client(client_id)
        if live is None:
            raise ReconcileError(f"client {client_id} absent after creation")
        problems = client_problems(live)
        current = realm.call(realm.url(f"/clients/{live['id']}/client-secret"))
        if not isinstance(current, dict) or current.get("value") != secret:
            problems.append("secret differs from the credentials environment")
        if problems:
            raise ReconcileError(f"client {client_id}: {'; '.join(problems)}")
        optional = realm.assigned(str(live["id"]), "optional")
        default = realm.assigned(str(live["id"]), "default")
        for name in declared["optional_scopes"]:
            if name in default:
                raise ReconcileError(
                    f"client {client_id} holds {name} as a default scope"
                )
            if name not in optional:
                scope_id = live_scopes[name]["id"]
                realm.call(
                    realm.url(
                        f"/clients/{live['id']}/optional-client-scopes/{scope_id}"
                    ),
                    method="PUT",
                )
                changes.append(f"client {client_id} granted optional {name}")
        for name in declared.get("excluded_default_scopes", []):
            if name not in default:
                continue
            scope_id = live_scopes.get(name, {}).get("id")
            if not scope_id:
                raise ReconcileError(
                    f"client {client_id}: default scope {name} is missing from realm"
                )
            realm.call(
                realm.url(f"/clients/{live['id']}/default-client-scopes/{scope_id}"),
                method="DELETE",
            )
            changes.append(f"client {client_id} removed default {name}")
            default.remove(name)
        if not set(declared["optional_scopes"]) <= realm.assigned(
            str(live["id"]), "optional"
        ):
            raise ReconcileError(
                f"client {client_id}: optional scopes missing after read-back"
            )
        remaining_excluded = set(
            declared.get("excluded_default_scopes", [])
        ) & realm.assigned(str(live["id"]), "default")
        if remaining_excluded:
            raise ReconcileError(
                f"client {client_id}: excluded default scopes remain {sorted(remaining_excluded)}"
            )
    # Remove only explicitly declared legacy grants, after every declared client,
    # secret and required optional scope has been reconciled and read back above.
    for declared in declaration["clients"]:
        barrier = declared.get("remove_optional_scopes_after_verified")
        if barrier is None:
            continue
        prerequisite_id = str(barrier["client_id"])
        prerequisite_declared = next(
            client
            for client in declaration["clients"]
            if client["client_id"] == prerequisite_id
        )
        prerequisite = realm.client(prerequisite_id)
        if prerequisite is None or client_problems(prerequisite):
            raise ReconcileError(
                f"scope-removal prerequisite client {prerequisite_id} is not verified"
            )
        prerequisite_secret = environ.get(prerequisite_declared["secret_env"], "")
        live_secret = realm.call(
            realm.url(f"/clients/{prerequisite['id']}/client-secret")
        )
        if (
            not prerequisite_secret
            or not isinstance(live_secret, dict)
            or live_secret.get("value") != prerequisite_secret
        ):
            raise ReconcileError(
                f"scope-removal prerequisite client {prerequisite_id} secret read-back failed"
            )
        expected_scopes = set(prerequisite_declared["optional_scopes"])
        assigned_optional = realm.assigned(str(prerequisite["id"]), "optional")
        if (
            not expected_scopes <= assigned_optional
            or (assigned_optional & capability) != expected_scopes
        ):
            raise ReconcileError(
                f"scope-removal prerequisite client {prerequisite_id} scope read-back failed"
            )
        source = realm.client(str(declared["client_id"]))
        if source is None:
            raise ReconcileError(
                f"scope-removal source client {declared['client_id']} is absent"
            )
        for name in barrier["scopes"]:
            if name not in realm.assigned(str(source["id"]), "optional"):
                continue
            scope_id = live_scopes[name]["id"]
            realm.call(
                realm.url(f"/clients/{source['id']}/optional-client-scopes/{scope_id}"),
                method="DELETE",
            )
            changes.append(
                f"client {declared['client_id']} removed optional {name} after {prerequisite_id} read-back"
            )
        remaining = realm.assigned(str(source["id"]), "optional")
        if set(barrier["scopes"]) & remaining:
            raise ReconcileError(
                f"client {declared['client_id']}: retired optional scope remains after read-back"
            )
    return changes


def _http(token: str | None) -> Call:
    def call(url: str, *, method: str = "GET", body: Any = None) -> Any:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                raw = response.read()
        except (urllib.error.URLError, OSError) as error:
            raise ReconcileError(
                f"{method} {urllib.parse.urlsplit(url).path} failed: "
                f"{getattr(error, 'code', type(error).__name__)}"
            ) from None
        return json.loads(raw) if raw else None

    return call


def admin_token(base: str, password: str) -> str:
    form = urllib.parse.urlencode(
        {
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": "cap-admin",
            "password": password,
        }
    ).encode()
    request = urllib.request.Request(
        f"{base}/realms/master/protocol/openid-connect/token",
        data=form,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return str(json.loads(response.read())["access_token"])
    except (urllib.error.URLError, OSError, KeyError, ValueError):
        raise ReconcileError("admin token request failed") from None


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else HERE / "service_clients.json"
    try:
        declaration = load(path)
        base = f"http://127.0.0.1:{os.environ['CAP_KEYCLOAK_PORT']}"
        token = admin_token(base, os.environ["CAP_KEYCLOAK_ADMIN_PASSWORD"])
        changes = reconcile(
            Realm(base, declaration["realm"], _http(token)), declaration, os.environ
        )
    except (ReconcileError, KeyError, ValueError) as error:
        print(f"ERROR: service clients not reconciled: {error}", file=sys.stderr)
        return 1
    print(f"keycloak service clients: {', '.join(changes) if changes else 'unchanged'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
