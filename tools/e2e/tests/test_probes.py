"""Read-only producer probes, exercised against LOCAL HTTP DOUBLES (self-tests only).

A double is a loopback server that answers the way the published boundary documents.
Nothing here observes a real service, so none of it is E2E-01 or integration evidence;
it shows that each probe asks the published route with the published auth, refuses a
wrong identity, and fails closed on every malformed, refused, slow or mismatched answer.
"""

from __future__ import annotations

import ast
import copy
import json
import re
import socket
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from cap_e2e import probes as probes_module
from cap_e2e.common import Status
from cap_e2e.preflight import REAL_PROBES, overall, run_preflight
from cap_e2e.probes import BOUNDARIES, NO_PROBE, PROBE_CONTEXT, PROBE_LIMIT
from cap_e2e.producers import PRODUCERS
from cap_e2e.records import REAL_DISPOSITION_STORES
from cap_e2e.runner import REAL_DRIVERS
from cap_e2e.scenario import load_scenario
from e2e_doubles import ROOT, fixture

BEARER = "double-token-0123456789"
REF = "E2E_PROBE_TEST_BEARER"
SERVICES = {
    "scheduler_planner": "manufacturing-scheduler",
    "plan_validator": "schedule-validator",
}
Reply = tuple[int, bytes]
Route = Callable[["Seen"], Reply]


@dataclass(frozen=True)
class Seen:
    method: str
    path: str
    query: dict[str, list[str]]
    authorization: str | None


class Double:
    """A loopback HTTP server. It records every request it receives."""

    def __init__(self, routes: dict[str, Route]) -> None:
        self.seen: list[Seen] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parts = urlsplit(self.path)
                request = Seen(
                    "GET",
                    parts.path,
                    parse_qs(parts.query),
                    self.headers.get("Authorization"),
                )
                outer.seen.append(request)
                route = routes.get(parts.path)
                status, body = route(request) if route else (404, b"{}")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if status in {301, 302, 307}:
                    self.send_header("Location", f"{outer.elsewhere}/stolen")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:  # the probe gave up (timeout, size bound)
                    return

            def do_POST(self) -> None:
                outer.seen.append(Seen("POST", self.path, {}, None))
                self.send_response(405)
                self.end_headers()

            do_PUT = do_PATCH = do_DELETE = do_POST

            def log_message(self, format: str, *args: Any) -> None:
                return

        self.elsewhere = ""
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> Double:
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.server.shutdown()
        self.server.server_close()


def as_json(value: Any) -> bytes:
    return json.dumps(value).encode()


def plan_item(**changes: Any) -> dict[str, Any]:
    plan = fixture("services/scheduler-service/contracts/v1/recovery-plan.v1.json")
    plan["world_id"] = PROBE_CONTEXT["world_id"]
    item: dict[str, Any] = {
        "contract": "scheduler.recovery-plan.v1",
        "authority": "CANDIDATE_ONLY",
        **PROBE_CONTEXT,
        "plan_id": plan["recovery_plan_id"],
        "plan_digest": plan["content_digest"],
        "recovery_plan": plan,
    }
    item.update(changes)
    return item


def evidence_item(**binding: Any) -> dict[str, Any]:
    item = fixture(
        "services/scheduler-service/contracts/v1/"
        "schedule-validation-evidence.development-fixture.json"
    )
    item["source_binding"] = {**item["source_binding"], **PROBE_CONTEXT, **binding}
    return item


ITEMS: dict[str, Callable[[], dict[str, Any]]] = {
    "scheduler_planner": plan_item,
    "plan_validator": evidence_item,
}


def routes_for(
    capability: str,
    items: list[Any] | None = None,
    *,
    service: str | None = None,
    override: Mapping[str, Route] | None = None,
) -> dict[str, Route]:
    """What a correct producer answers; ``override`` replaces one path's answer."""
    listed = [] if items is None else items

    def health(_: Seen) -> Reply:
        named = SERVICES[capability] if service is None else service
        return 200, as_json({"status": "ok", "service": named})

    def listing(request: Seen) -> Reply:
        if request.authorization is None:
            return 401, as_json({"detail": "denied"})
        if request.authorization != f"Bearer {BEARER}":
            return 403, as_json({"detail": "denied"})
        return 200, as_json({"items": listed})

    path = BOUNDARIES[capability][0].list_path
    return {"/healthz": health, path: listing, **(override or {})}


def binding(double: Double, capability: str, **changes: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "endpoint": double.base,
        "identity": SERVICES[capability],
        "credential_ref": REF,
    }
    value.update(changes)
    return value


def probe(
    capability: str, bound: dict[str, Any], root: Path = ROOT
) -> tuple[Status, str]:
    producer = next(p for p in PRODUCERS if p.capability == capability)
    return probes_module.build_probes(root)[capability](producer, bound)


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(REF, BEARER)


CAPABILITIES = sorted(BOUNDARIES)
both = pytest.mark.parametrize("capability", CAPABILITIES)


def test_only_published_owned_read_boundaries_have_a_probe() -> None:
    assert set(REAL_PROBES) == set(BOUNDARIES) == set(SERVICES)
    by_capability = {p.capability: p for p in PRODUCERS}
    for capability, (boundary, _) in BOUNDARIES.items():
        producer = by_capability[capability]
        assert producer.owner == "Batu" and producer.contract == boundary.contract
        assert boundary.list_path.startswith("/internal/v1/")
    # A boundary that is not probed says why, and is never a probe.
    assert not set(NO_PROBE) & set(REAL_PROBES)
    # Every producer that declares a contract but has no probe must say why.
    declared = {p.capability for p in PRODUCERS if p.contract is not None}
    assert declared - set(REAL_PROBES) <= set(NO_PROBE)
    # No driver, disposition store or frozen scenario is created by probes.
    assert REAL_DRIVERS == {} and REAL_DISPOSITION_STORES == {}
    assert load_scenario().document["freeze_status"] == "NOT_FROZEN"


SOURCES = {
    "scheduler_planner": (
        "services/scheduler-service/src/manufacturing_scheduler/api.py",
        "manufacturing-scheduler",
    ),
    "plan_validator": (
        "tools/demo-runtime/src/cap_demo_runtime/validator_api.py",
        "schedule-validator",
    ),
}


def get_routes(source: str) -> dict[str, set[str]]:
    """``{path: handler parameter names}`` of every ``@app.get(path)`` in ``source``."""
    return {
        call.args[0].value: {arg.arg for arg in node.args.args}
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef)
        for call in node.decorator_list
        if isinstance(call, ast.Call)
        and ast.unparse(call.func) == "app.get"
        and isinstance(call.args[0], ast.Constant)
        and isinstance(call.args[0].value, str)
    }


@both
def test_the_probe_is_bound_to_the_real_producer_source(capability: str) -> None:
    """Route, read scope and identity are the ones the producer code actually serves."""
    boundary, _ = BOUNDARIES[capability]
    source_path, service = SOURCES[capability]
    source = (ROOT / source_path).read_text("utf-8")
    # A GET registration, not just the path text: a POST shares the planner's path.
    routes = get_routes(source)
    assert {*PROBE_CONTEXT, "limit"} <= routes[boundary.list_path]
    assert f'"{boundary.scope}"' in source
    assert f'"{service}"' in source
    assert "/healthz" in routes
    registered = json.loads(
        (ROOT / f"packages/contracts/registry/{boundary.contract}.json").read_text()
    )
    assert registered["canonical_producer"] == "scheduler-service"
    assert registered["semantic_owner"] == "Batuhan Kaya"


@both
def test_an_empty_boundary_passes_only_as_reachable(capability: str) -> None:
    with Double(routes_for(capability)) as double:
        status, detail = probe(capability, binding(double, capability))
        seen = double.seen
    assert status is Status.PASS
    assert "not exercised" in detail and "0 " in detail
    assert BEARER not in detail and double.base not in detail
    assert {r.method for r in seen} == {"GET"}
    health, anonymous, scoped = seen
    assert health.path == "/healthz" and health.authorization is None
    path = BOUNDARIES[capability][0].list_path
    assert (anonymous.path, anonymous.authorization) == (path, None)
    assert (scoped.path, scoped.authorization) == (path, f"Bearer {BEARER}")
    expected = {**PROBE_CONTEXT, "limit": str(PROBE_LIMIT)}
    assert {k: v[0] for k, v in scoped.query.items()} == expected


@both
def test_a_real_contract_instance_is_validated(capability: str) -> None:
    item = ITEMS[capability]()
    with Double(routes_for(capability, [item])) as double:
        status, detail = probe(capability, binding(double, capability))
    assert status is Status.PASS and "1 " in detail and "not exercised" not in detail


@both
def test_an_instance_that_breaks_the_registered_schema_fails(capability: str) -> None:
    item = ITEMS[capability]()
    del item["recovery_plan" if capability == "scheduler_planner" else "status"]
    item = {**item, "unpublished_field": "SECRET-VALUE"}
    with Double(routes_for(capability, [item])) as double:
        status, detail = probe(capability, binding(double, capability))
    assert status is Status.FAIL and "SECRET-VALUE" not in detail


def test_a_plan_bound_to_another_context_or_identity_fails() -> None:
    cases = [
        plan_item(world_id="another-world"),
        plan_item(run_id="another-run"),
        plan_item(authority="ACTIVE"),
        plan_item(contract="scheduler.recovery-plan.v2"),
        plan_item(plan_id="another-plan"),
        plan_item(plan_digest="0" * 64),
    ]
    inner = plan_item()
    inner["recovery_plan"]["world_id"] = "another-world"
    cases.append(inner)
    for item in cases:
        with Double(routes_for("scheduler_planner", [item])) as double:
            status, _ = probe("scheduler_planner", binding(double, "scheduler_planner"))
        assert status is Status.FAIL


def test_evidence_bound_to_another_context_fails() -> None:
    name = "plan_validator"
    for key in PROBE_CONTEXT:
        routes = routes_for(name, [evidence_item(**{key: "other"})])
        with Double(routes) as double:
            assert probe(name, binding(double, name))[0] is Status.FAIL


def test_evidence_with_a_null_context_is_never_a_context_bound_pass() -> None:
    """Contract semantics: null in source_binding means *unavailable*. A schema-valid
    instance that does not carry the queried context is not proven to belong to it."""
    name = "plan_validator"
    nulls = [
        {"world_id": None},
        {"run_id": None},
        {"branch_id": None},
        {"world_id": None, "run_id": None, "branch_id": None},
    ]
    for changes in nulls:
        item = evidence_item(**changes)
        assert [item["source_binding"][k] for k in changes] == [None] * len(changes)
        with Double(routes_for(name, [item])) as double:
            status, detail = probe(name, binding(double, name))
        assert status is Status.UNAVAILABLE and status is not Status.PASS
        assert "not proven" in detail and all(k in detail for k in changes)
        assert "instance(s) validated" not in detail
    # A definite mismatch still outranks an unavailable field.
    mixed = evidence_item(world_id="other", run_id=None)
    with Double(routes_for(name, [mixed])) as double:
        assert probe(name, binding(double, name))[0] is Status.FAIL
    # Preflight carries the same disposition, with owner, node and contract.
    item = evidence_item(branch_id=None)
    with Double(routes_for(name, [item])) as double:
        findings, _ = run_preflight(load_scenario(), bindings_for(double, name), ROOT)
    found = next(f for f in findings if f.check == f"producer.{name}")
    assert found.status is Status.UNAVAILABLE and found.owner and found.artifact


@both
def test_a_missing_or_unusable_credential_is_unavailable_and_sends_nothing(
    capability: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    scope = BOUNDARIES[capability][0].scope
    with Double(routes_for(capability)) as double:
        unbound = binding(double, capability, credential_ref=None)
        status, detail = probe(capability, unbound)
        assert status is Status.UNAVAILABLE and scope in detail
        monkeypatch.delenv(REF)
        assert probe(capability, binding(double, capability))[0] is Status.UNAVAILABLE
        monkeypatch.setenv(REF, "bad token\r\nX-Injected: 1")
        assert probe(capability, binding(double, capability))[0] is Status.UNAVAILABLE
        assert double.seen == []


@both
@pytest.mark.parametrize(
    "endpoint",
    [
        "ftp://host",
        "http://",
        "http://h/x?a=b",
        "http://h/#f",
        "host:80",
        # urlsplit/hostname/port raise ValueError on these: a FAIL, never a crash.
        "http://[::1",
        "http://[::1]x",
        "http://h:notaport",
        "http://h:99999",
        "http://h:0",
        "http://h:-1",
        # An empty query or fragment would swallow the appended route.
        "http://h?",
        "http://h#",
        # Characters that cannot be sent in a request.
        "http://ho st",
        "http://h\t",
        " http://h",
        "http://h\x00",
        "http://h\n",
        "http://h ",
        # Read differently by different parsers.
        "http://h:",
        "http://h%20x",
        "http://h\\x",
        "http://a..b",
        "http://[::g]",
    ],
)
def test_an_endpoint_that_is_not_a_plain_base_url_fails(
    capability: str, endpoint: str
) -> None:
    bound = {
        "endpoint": endpoint,
        "identity": SERVICES[capability],
        "credential_ref": REF,
    }
    status, detail = probe(capability, bound)
    assert status is Status.FAIL and "plain http(s) base URL" in detail
    assert endpoint not in detail


@both
@pytest.mark.parametrize(
    "path",
    ["/x", "/x/", "/internal/v1", "//", "/a/b", "/%2e%2e/", "/;p", "?", "#"],
)
def test_a_non_root_path_fails_without_any_request(capability: str, path: str) -> None:
    """The binding is a plain base URL: the probe must not append its route under it."""
    with Double(routes_for(capability, [ITEMS[capability]()])) as double:
        status, detail = probe(
            capability, binding(double, capability, endpoint=double.base + path)
        )
        assert double.seen == []
    assert status is Status.FAIL and "plain http(s) base URL" in detail
    assert path not in detail


@both
@pytest.mark.parametrize("suffix", ["", "/"])
def test_an_empty_or_root_path_is_accepted(capability: str, suffix: str) -> None:
    with Double(routes_for(capability)) as double:
        bound = binding(double, capability, endpoint=double.base + suffix)
        assert probe(capability, bound)[0] is Status.PASS
        assert {r.path for r in double.seen} == {
            "/healthz",
            BOUNDARIES[capability][0].list_path,
        }


@pytest.mark.parametrize(
    "endpoint",
    [
        "HTTP://h",
        "https://scheduler.internal:8443/",
        "http://cap_scheduler:65535",
        "http://[::1]:80",
        "http://127.0.0.1",
    ],
)
def test_a_plain_base_url_is_recognised(endpoint: str) -> None:
    assert probes_module._base_url(endpoint) == endpoint.rstrip("/")


@both
def test_a_malformed_endpoint_is_a_finding_not_a_preflight_crash(
    capability: str,
) -> None:
    with Double({}) as double:
        template = bindings_for(double, capability, endpoint="http://[::1")
    findings, _ = run_preflight(load_scenario(), template, ROOT)
    found = next(f for f in findings if f.check == f"producer.{capability}")
    assert found.status is Status.FAIL
    assert found.owner and found.node and found.artifact
    assert overall(findings) is Status.FAIL


@both
def test_an_unreachable_endpoint_is_unavailable(capability: str) -> None:
    with Double({}) as double:
        closed = binding(double, capability)
    assert probe(capability, closed)[0] is Status.UNAVAILABLE


@both
def test_a_slow_producer_times_out_as_unavailable(
    capability: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(_: Seen) -> Reply:
        time.sleep(1.5)
        return 200, b"{}"

    monkeypatch.setattr(probes_module, "PROBE_TIMEOUT_S", 0.2)
    with Double(routes_for(capability, override={"/healthz": slow})) as double:
        started = time.monotonic()
        status, _ = probe(capability, binding(double, capability))
    assert status is Status.UNAVAILABLE and time.monotonic() - started < 1.2


class RawServer:
    """A loopback socket that sends raw bytes: answers no HTTP library would send."""

    def __init__(self, payload: bytes, *, drip: float = 0.0, hold: float = 0.0):
        self.payload, self.drip, self.hold = payload, drip, hold
        self.server = socket.create_server(("127.0.0.1", 0))
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        try:
            connection, _ = self.server.accept()
            with connection:
                connection.recv(65536)
                step = 1 if self.drip else max(1, len(self.payload))
                for start in range(0, len(self.payload), step):
                    connection.sendall(self.payload[start : start + step])
                    time.sleep(self.drip)
                time.sleep(self.hold)
        except OSError:  # the probe gave up
            return

    def __enter__(self) -> str:
        self.thread.start()
        return f"http://127.0.0.1:{self.server.getsockname()[1]}"

    def __exit__(self, *_: object) -> None:
        self.server.close()


OK_HEAD = b"HTTP/1.1 200 OK\r\n"


@both
@pytest.mark.parametrize(
    ("payload", "hold"),
    [
        (b"not http at all\r\n\r\n", 0.0),
        (OK_HEAD + b"Transfer-Encoding: chunked\r\n\r\n10\r\nabc", 0.0),
        # The body of an error status stalls after the headers.
        (b"HTTP/1.1 500 X\r\nContent-Length: 10\r\n\r\n", 1.5),
        # The peer hangs up before the announced length: the part is not the answer.
        (OK_HEAD + b"Content-Length: 50\r\n\r\n{}", 0.0),
    ],
    ids=["bad-status-line", "truncated-chunk", "stalled-error-body", "short-body"],
)
def test_a_broken_http_answer_is_a_finding_not_a_crash(
    capability: str, payload: bytes, hold: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes_module, "PROBE_TIMEOUT_S", 0.2)
    with RawServer(payload, hold=hold) as base:
        bound = {
            "endpoint": base,
            "identity": SERVICES[capability],
            "credential_ref": REF,
        }
        status, detail = probe(capability, bound)
    assert status is Status.UNAVAILABLE
    assert "complete HTTP answer" in detail and "not http" not in detail


@both
@pytest.mark.parametrize(
    "payload",
    [
        OK_HEAD + b"Content-Length: 400\r\n\r\n" + b" " * 400,
        OK_HEAD + b"Connection: close\r\n\r\n" + b" " * 400,
        OK_HEAD + b"X-Slow: " + b"a" * 400,
    ],
    ids=["sized-body", "close-delimited-body", "headers"],
)
def test_the_timeout_bounds_a_whole_answer_not_each_read(
    capability: str, payload: bytes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every byte arrives well inside the timeout; the whole answer takes 20 s."""
    monkeypatch.setattr(probes_module, "PROBE_TIMEOUT_S", 0.3)
    with RawServer(payload, drip=0.05) as base:
        bound = {
            "endpoint": base,
            "identity": SERVICES[capability],
            "credential_ref": REF,
        }
        started = time.monotonic()
        status, _ = probe(capability, bound)
        elapsed = time.monotonic() - started
        # The abandoned read does not outlive the probe: its socket is shut down.
        for worker in threading.enumerate():
            if worker.name == probes_module.PROBE_THREAD:
                worker.join(1.0)
                assert not worker.is_alive()
    assert status is Status.UNAVAILABLE and elapsed < 1.5


@both
def test_host_proxy_variables_never_see_a_request(
    capability: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with Double({}) as proxy, Double(routes_for(capability)) as double:
        for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
            monkeypatch.setenv(name, proxy.base)
        for name in ("no_proxy", "NO_PROXY"):
            monkeypatch.delenv(name, raising=False)
        assert probe(capability, binding(double, capability))[0] is Status.PASS
        assert proxy.seen == []


DEEP = b"[" * 100_000


@both
def test_an_answer_nested_too_deeply_to_read_fails(capability: str) -> None:
    override = {"/healthz": lambda _: (200, DEEP)}
    with Double(routes_for(capability, override=override)) as double:
        assert probe(capability, binding(double, capability))[0] is Status.FAIL

    def listing(request: Seen) -> Reply:
        return (401, b"{}") if request.authorization is None else (200, DEEP)

    path = BOUNDARIES[capability][0].list_path
    with Double(routes_for(capability, override={path: listing})) as double:
        assert probe(capability, binding(double, capability))[0] is Status.FAIL


@both
def test_an_item_nested_too_deeply_to_validate_fails(capability: str) -> None:
    """Parses as JSON, but recurses past the limit while it is being validated."""
    for depth, item in (
        (300, "{}"),
        (600, "{}"),
        (900, "{}"),
        (950, "{}"),
        # Nested under published fields, where validation has to describe it.
        (950, '{{"status": {}, "recovery_plan": {}}}'),
    ):
        nested = "[" * depth + "]" * depth
        body = f'{{"items": [{item.format(nested, nested)}]}}'.encode()

        def listing(request: Seen, answer: bytes = body) -> Reply:
            return (401, b"{}") if request.authorization is None else (200, answer)

        path = BOUNDARIES[capability][0].list_path
        with Double(routes_for(capability, override={path: listing})) as double:
            assert probe(capability, binding(double, capability))[0] is Status.FAIL


@both
def test_a_different_service_identity_fails(capability: str) -> None:
    for served in ("another-service", ""):
        with Double(routes_for(capability, service=served)) as double:
            status, detail = probe(capability, binding(double, capability))
            # Nothing follows the liveness read, and no token ever reached it.
            assert [r.path for r in double.seen] == ["/healthz"]
            assert all(r.authorization is None for r in double.seen)
        assert status is Status.FAIL and "identity" in detail
    with Double(routes_for(capability)) as double:
        wrong = binding(double, capability, identity="another-service")
        assert probe(capability, wrong)[0] is Status.FAIL
    without = {"/healthz": lambda _: (200, as_json({"status": "ok"}))}
    with Double(routes_for(capability, override=without)) as double:
        assert probe(capability, binding(double, capability))[0] is Status.FAIL


@both
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ((503, b"{}"), Status.UNAVAILABLE),
        ((500, b""), Status.UNAVAILABLE),
        ((404, b"{}"), Status.FAIL),
        ((200, b"not json"), Status.FAIL),
        ((200, b"[]"), Status.FAIL),
    ],
)
def test_an_unhealthy_or_foreign_liveness_answer_is_classified(
    capability: str, answer: Reply, expected: Status
) -> None:
    override = {"/healthz": lambda _: answer}
    with Double(routes_for(capability, override=override)) as double:
        assert probe(capability, binding(double, capability))[0] is expected


@both
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ((200, b'{"items": []}'), Status.FAIL),  # an anonymous read was accepted
        ((403, b"{}"), Status.FAIL),
        ((404, b"{}"), Status.FAIL),
        ((500, b""), Status.UNAVAILABLE),
        ((502, b""), Status.UNAVAILABLE),
        ((503, b"{}"), Status.UNAVAILABLE),
    ],
)
def test_a_boundary_that_does_not_refuse_anonymous_reads_fails(
    capability: str, answer: Reply, expected: Status
) -> None:
    path = BOUNDARIES[capability][0].list_path
    with Double(routes_for(capability, override={path: lambda _: answer})) as double:
        status, _ = probe(capability, binding(double, capability))
        assert all(r.authorization is None for r in double.seen)  # token not sent yet
    assert status is expected


@both
@pytest.mark.parametrize("refused", [401, 403])
def test_a_refused_credential_is_unavailable_not_a_producer_failure(
    capability: str, refused: int
) -> None:
    def listing(request: Seen) -> Reply:
        return (401, b"{}") if request.authorization is None else (refused, b"{}")

    path = BOUNDARIES[capability][0].list_path
    with Double(routes_for(capability, override={path: listing})) as double:
        status, detail = probe(capability, binding(double, capability))
    assert status is Status.UNAVAILABLE
    assert BOUNDARIES[capability][0].scope in detail and BEARER not in detail


@both
@pytest.mark.parametrize(
    "answer",
    [
        (200, b"not json"),
        (200, b"[]"),
        (200, b'{"items": {}}'),
        (200, b'{"items": [], "extra": 1}'),
        (200, b"{}"),
        (404, b"{}"),
        (409, b"{}"),
    ],
)
def test_a_response_that_is_not_the_published_envelope_fails(
    capability: str, answer: Reply
) -> None:
    def listing(request: Seen) -> Reply:
        return (401, b"{}") if request.authorization is None else answer

    path = BOUNDARIES[capability][0].list_path
    with Double(routes_for(capability, override={path: listing})) as double:
        assert probe(capability, binding(double, capability))[0] is Status.FAIL


@both
def test_a_producer_that_ignores_the_limit_fails(capability: str) -> None:
    items = [ITEMS[capability](), ITEMS[capability]()]
    with Double(routes_for(capability, items)) as double:
        assert probe(capability, binding(double, capability))[0] is Status.FAIL


@both
def test_an_oversized_answer_fails_closed(
    capability: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probes_module, "MAX_BODY_BYTES", 64)
    with Double(routes_for(capability, [ITEMS[capability]()])) as double:
        assert probe(capability, binding(double, capability))[0] is Status.FAIL


@both
def test_a_redirect_never_carries_the_token_elsewhere(capability: str) -> None:
    path = BOUNDARIES[capability][0].list_path

    def listing(request: Seen) -> Reply:
        return (401, b"{}") if request.authorization is None else (302, b"{}")

    routes = routes_for(capability, override={path: listing})
    with Double({}) as elsewhere, Double(routes) as double:
        double.elsewhere = elsewhere.base
        status, _ = probe(capability, binding(double, capability))
        assert elsewhere.seen == []
    assert status is Status.FAIL


@both
def test_a_registered_schema_that_does_not_match_its_digest_is_not_trusted(
    capability: str, tmp_path: Path
) -> None:
    boundary, _ = BOUNDARIES[capability]
    registry = tmp_path / "packages/contracts/registry"
    registry.mkdir(parents=True)
    registered = ROOT / f"packages/contracts/registry/{boundary.contract}.json"
    entry = json.loads(registered.read_text())
    schema = tmp_path / entry["output_schema"]["path"]
    schema.parent.mkdir(parents=True)
    schema.write_text("{}")
    with Double(routes_for(capability)) as double:
        bound = binding(double, capability)
        copied = copy.deepcopy(entry)
        (registry / f"{boundary.contract}.json").write_text(json.dumps(copied))
        assert probe(capability, bound, tmp_path)[0] is Status.FAIL  # digest differs
        (registry / f"{boundary.contract}.json").unlink()
        assert probe(capability, bound, tmp_path)[0] is Status.FAIL  # not registered
        assert double.seen == []


def test_a_probe_only_ever_sends_get_requests() -> None:
    source = (ROOT / "tools/e2e/src/cap_e2e/probes.py").read_text("utf-8")
    assert re.findall(r'method="(\w+)"', source) == ["GET"]
    for capability in CAPABILITIES:
        with Double(routes_for(capability, [ITEMS[capability]()])) as double:
            probe(capability, binding(double, capability))
            assert {r.method for r in double.seen} == {"GET"}


def bindings_for(double: Double, capability: str, **changes: Any) -> dict[str, Any]:
    return {
        "schema": "cap.e2e-bindings/v1",
        "environment_id": "INTEGRATION",
        "release_manifest": None,
        "deployment_record": None,
        "environment_manifest": None,
        "stage_timeout_s": 30,
        "approval_timeout_s": 60,
        "producers": {capability: binding(double, capability, **changes)},
        "oracle_denied_credential_refs": {
            "vision": None,
            "ai": None,
            "scheduler": None,
        },
    }


@both
def test_preflight_reports_the_probe_and_still_blocks_a_run(capability: str) -> None:
    scenario = load_scenario()
    with Double(routes_for(capability, [ITEMS[capability]()])) as double:
        findings, _ = run_preflight(scenario, bindings_for(double, capability), ROOT)
    by_check = {f.check: f for f in findings}
    found = by_check[f"producer.{capability}"]
    producer = next(p for p in PRODUCERS if p.capability == capability)
    assert found.status is Status.PASS
    assert (found.node, found.owner) == (producer.node, producer.owner)
    assert found.artifact == producer.contract
    # Every other producer is still missing, and the scenario is still not frozen.
    others = [f for f in findings if f.check.startswith("producer.") and f is not found]
    assert others and all(f.status is Status.UNAVAILABLE for f in others)
    assert by_check["scenario.frozen"].status is Status.UNAVAILABLE
    assert overall(findings) is Status.UNAVAILABLE


@both
def test_preflight_keeps_an_unreachable_probe_unavailable_with_owner_and_contract(
    capability: str,
) -> None:
    with Double({}) as double:
        closed = bindings_for(double, capability)
    findings, _ = run_preflight(load_scenario(), closed, ROOT)
    found = next(f for f in findings if f.check == f"producer.{capability}")
    assert found.status is Status.UNAVAILABLE
    assert found.owner and found.node and found.artifact


def test_producers_without_a_contract_row_have_a_specific_reason() -> None:
    without = {p.capability for p in PRODUCERS if p.contract is None}
    assert {"ai_triage", "hitl_approval", "durable_automation"} <= without
    assert {"ai_triage", "hitl_approval", "durable_automation"} <= set(NO_PROBE)


@pytest.mark.parametrize("capability", sorted(NO_PROBE))
def test_an_unprobed_boundary_names_the_missing_contract_and_owner(
    capability: str,
) -> None:
    producer = next(p for p in PRODUCERS if p.capability == capability)
    reason = NO_PROBE[capability]
    # Every reason names the producer row's exact owner spelling and canonical node.
    assert f"owner {producer.owner}" in reason and producer.node in reason
    if producer.contract is None:
        # No contract in the row: the reason says what is missing.
        assert reason.startswith("missing contract:")
    else:
        # A declared contract that is not probed: the reason names that contract.
        assert producer.contract in reason
    bound = {
        capability: {
            "endpoint": "http://127.0.0.1:9",
            "identity": "x",
            "credential_ref": REF,
        }
    }
    with Double({}) as double:
        template = bindings_for(double, "scheduler_planner")
    findings, _ = run_preflight(load_scenario(), {**template, "producers": bound}, ROOT)
    found = next(f for f in findings if f.check == f"producer.{capability}")
    assert found.status is Status.UNAVAILABLE
    assert NO_PROBE[capability] in found.detail
    assert found.owner == producer.owner and found.node == producer.node
    assert found.artifact == (
        producer.contract or "no published contract for this boundary"
    )
