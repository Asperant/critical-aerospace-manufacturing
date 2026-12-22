"""WP-SEC-001: the browser-client reconciler only adds declared origins (fake Keycloak)."""

from __future__ import annotations

import importlib.util
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

HERE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "keycloak_clients", HERE / "keycloak_clients.py"
)
assert _spec and _spec.loader
kc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(kc)

COMPOSE = yaml.safe_load((HERE / "compose.yaml").read_text("utf-8"))
INGRESS = "https://localhost:${CAP_INGRESS_PORT:-29443}"
TAILNET = "https://demo.example.ts.net"


def test_declared_entries_include_the_ingress_origin() -> None:
    redirects, origins = kc.declared(COMPOSE)
    assert f"{INGRESS}/v1/session/callback" in redirects
    assert INGRESS in origins


def test_merge_keeps_foreign_entries_and_adds_only_missing_ones() -> None:
    live = {"id": "x", "redirectUris": ["a", f"{TAILNET}/cb"], "webOrigins": [TAILNET]}
    result = kc.merged(live, ["a", "b"], ["o"])
    assert result["redirectUris"] == ["a", f"{TAILNET}/cb", "b"]
    assert result["webOrigins"] == [TAILNET, "o"]
    assert kc.missing(result, ["a", "b"], ["o"]) == []


def test_a_malformed_live_client_is_refused() -> None:
    with pytest.raises(kc.ReconcileError):
        kc.missing({"redirectUris": None, "webOrigins": []}, ["a"], [])


class FakeKeycloak(BaseHTTPRequestHandler):
    clients: list[dict[str, Any]] = []
    roles: list[dict[str, Any]] = []
    puts: list[dict[str, Any]] = []
    posted_roles: list[dict[str, Any]] = []
    drop_on_put = False

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass

    def _send(self, status: int, payload: object | None = None) -> None:
        body = b"" if payload is None else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path.endswith("/roles"):
            role = json.loads(raw)
            type(self).posted_roles.append(role)
            if not self.drop_on_put:
                self.roles.append(role)
            return self._send(201)
        self._send(200, {"access_token": "t"})

    def do_GET(self) -> None:
        if self.headers.get("Authorization") != "Bearer t":
            return self._send(401)
        if self.path.endswith("/roles"):
            return self._send(200, self.roles)
        if "?clientId=" in self.path:
            return self._send(200, self.clients)
        return self._send(200, self.clients[0])

    def do_PUT(self) -> None:
        document = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).puts.append(document)
        if not self.drop_on_put:
            self.clients[0] = document
        self._send(204)


@pytest.fixture
def keycloak() -> Iterator[str]:
    FakeKeycloak.clients = [
        {
            "id": "c1",
            "clientId": kc.CLIENT_ID,
            "redirectUris": ["old", f"{TAILNET}/cb"],
            "webOrigins": [TAILNET],
            "publicClient": True,
        }
    ]
    FakeKeycloak.roles = [{"name": "demo-operator", "description": "kept as is"}]
    FakeKeycloak.puts = []
    FakeKeycloak.posted_roles = []
    FakeKeycloak.drop_on_put = False
    server = HTTPServer(("127.0.0.1", 0), FakeKeycloak)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def test_missing_origins_are_added_and_read_back(keycloak: str) -> None:
    assert kc.reconcile(keycloak, "pw", ["old", "new"], ["o"]) == "updated"
    (put,) = FakeKeycloak.puts
    assert put["redirectUris"] == ["old", f"{TAILNET}/cb", "new"]
    assert put["webOrigins"] == [TAILNET, "o"]
    assert put["publicClient"] is True  # every other setting is sent back unchanged


def test_a_covered_client_is_not_written(keycloak: str) -> None:
    assert kc.reconcile(keycloak, "pw", ["old"], [TAILNET]) == "unchanged"
    assert FakeKeycloak.puts == []


def test_a_write_that_does_not_read_back_fails(keycloak: str) -> None:
    FakeKeycloak.drop_on_put = True
    with pytest.raises(kc.ReconcileError, match="read-back"):
        kc.reconcile(keycloak, "pw", ["new"], [])


def test_an_ambiguous_client_is_refused(keycloak: str) -> None:
    FakeKeycloak.clients = FakeKeycloak.clients * 2
    with pytest.raises(kc.ReconcileError, match="unique"):
        kc.reconcile(keycloak, "pw", ["new"], [])
    assert FakeKeycloak.puts == []


def test_an_unreachable_keycloak_is_an_error_without_secrets() -> None:
    with pytest.raises(kc.ReconcileError) as error:
        kc.reconcile("http://127.0.0.1:9", "secret-pw", ["new"], [])
    assert "secret-pw" not in str(error.value)


PERSONAS = {
    "ops-controller",
    "scheduling-engineer",
    "quality-engineer",
    "maintenance-engineer",
    "process-engineer",
    "ops-manager",
    "platform-admin",
    "auditor",
}


def test_the_realm_declares_one_role_per_02_persona() -> None:
    names = {role["name"] for role in kc.declared_roles(COMPOSE)}
    assert PERSONAS | {"demo-operator", "MANUFACTURING_OPERATIONS"} <= names


def test_schedule_approval_role_is_separate_from_ops_manager() -> None:
    roles = {role["name"]: role for role in kc.declared_roles(COMPOSE)}
    assert roles["MANUFACTURING_OPERATIONS"]["name"] != roles["ops-manager"]["name"]


def test_missing_roles_are_created_and_existing_ones_untouched(keycloak: str) -> None:
    roles = [
        {"name": "demo-operator", "description": "new text"},
        {"name": "auditor", "description": "a"},
    ]
    assert kc.reconcile_roles(keycloak, "pw", roles) == "1 added"
    assert FakeKeycloak.posted_roles == [{"name": "auditor", "description": "a"}]
    assert FakeKeycloak.roles[0] == {
        "name": "demo-operator",
        "description": "kept as is",
    }
    assert kc.reconcile_roles(keycloak, "pw", roles) == "unchanged"


def test_a_role_that_does_not_read_back_fails(keycloak: str) -> None:
    FakeKeycloak.drop_on_put = True
    with pytest.raises(kc.ReconcileError, match="read-back"):
        kc.reconcile_roles(keycloak, "pw", [{"name": "auditor", "description": "a"}])
