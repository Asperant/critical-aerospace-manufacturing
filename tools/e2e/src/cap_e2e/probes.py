"""Read-only probes of producer boundaries with a published endpoint, auth and contract.

A probe only issues ``GET`` requests. It never creates, approves, dispatches or changes
anything, and it never records a token, URL or response body in a finding. Only
boundaries owned by this work package's owner (Scheduler planner, Schedule Validator)
have a probe: a boundary owned by another team needs that team's published read
contract first, and a side-effecting boundary is never probed (see ``NO_PROBE``).

PASS means exactly this and no more: the bound endpoint answers as the bound service
identity, refuses an anonymous read, accepts the bound credential, answers with the
published envelope, and every returned contract instance validates against the
registered output schema and is shown to be bound to the queried context. An instance
that carries no value for that context (null = unavailable) is UNAVAILABLE, never PASS.
It is *not* a scenario run, and with nothing stored for the probe context the response
contract itself was not exercised; the finding says so.
"""

from __future__ import annotations

import contextlib
import http.client
import ipaddress
import json
import os
import re
import socket
import threading
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from cap_e2e.common import Status, read_json, schema_errors, sha256
from cap_e2e.producers import Producer

Probe = Callable[[Producer, Mapping[str, Any]], tuple[Status, str]]

PROBE_TIMEOUT_S = 10  # total for one request, connect to last byte
PROBE_THREAD = "cap-e2e-probe"
MAX_BODY_BYTES = 2 * 1024 * 1024
# A reserved context that no scenario uses: the probe reads, it never seeds.
PROBE_CONTEXT = {
    "world_id": "e2e-preflight-probe",
    "run_id": "e2e-preflight-probe",
    "branch_id": "e2e-preflight-probe",
}
PROBE_LIMIT = 1
_TOKEN = re.compile(r"^[A-Za-z0-9._~+/=-]{8,}$")
# Only ``http(s)://host[:port][/]``: no userinfo, path, query or fragment (even an
# empty one), percent escape, backslash, whitespace or control character.
_BASE_URL = re.compile(
    r"(?i:https?)://"
    r"(?:\[(?P<v6>[0-9A-Fa-f:.]+)\]|[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.?)"
    r"(?::(?P<port>[0-9]{1,5}))?/?"
)

NO_PROBE: Mapping[str, str] = {
    "simulator_execution": (
        "owner Batu, DN-SIM-COREINT: simulator.dispatch-intake.v1 is a COMMAND "
        "(physical dispatch intake); a side-effecting boundary is not probed and no "
        "read-only boundary is declared for this producer"
    ),
    "core_command": (
        "owner Asrın, DN-CORE-CMDEXEC: core.operational-command.v1 is a Core COMMAND "
        "(canonical state mutation); a side-effecting boundary is not probed and no "
        "read-only boundary of this producer is declared for E2E-01"
    ),
    "protected_execution": (
        "owner Batu, DN-AUTO-EXEC: core.operational-command.v1 is a Core COMMAND "
        "(semantic owner Asrın); a protected action is never probed"
    ),
    "vision_serving": (
        "owner Selman, DN-VIS-SERVING: vision.inspection-observation.v1 is an event; "
        "its read query contract (vision.inspection-observation-query.v1) declares "
        "other consumers, so it is not consumed here without the owner's decision"
    ),
    "ai_triage": (
        "missing contract: the E2E-01 row declares none (owner Asrın, DN-AI-RCA). "
        "The registered ai.application-invocation.v1 and ai.rca-invocation.v2 are "
        "authenticated invocations of triage/RCA, not read-only state, and declare "
        "other consumers; the AI owner must declare the E2E-01 boundary contract"
    ),
    "hitl_approval": (
        "missing contract: the E2E-01 row declares none (owner Asrın, "
        "DN-HITL-APPROVAL). The registered hitl.approval-requests.v1 is a "
        "participant-scoped listing for the BFF Approval Center, and approval "
        "decisions are authenticated human input, so no approval state is read or "
        "produced here; the HITL owner must declare the E2E-01 boundary contract"
    ),
    "durable_automation": (
        "missing contract: the E2E-01 row declares none (owner Batu, DN-AUTO-DURABLE) "
        "and the NOT_FROZEN checkpoint does not require one. An authenticated "
        "automation.workflow-history.v1 read exists, but it is an audit projection "
        "that does not prove the durable workflow runtime or definition; declaring "
        "it for this row needs an owner decision on producers and the checkpoint"
    ),
}
"""Why a capability has no probe. Each names the missing contract or the published
one and why it cannot be probed, with the owner, using only facts read from the
contract registry, the producer authority table and the producer code; no route is
invented and no other owner's producer is implemented here."""


@dataclass(frozen=True)
class Boundary:
    """One published read boundary: where, how it authenticates and what it returns."""

    capability: str
    contract: str
    list_path: str
    scope: str
    clients: str


Verdict = tuple[list[str], list[str]]
"""``(violations, unproven)``: a violation is a FAIL; an unproven fact is a valid
instance whose binding to the queried context cannot be shown, so never a PASS."""


def _instance_plan(item: object, schema: Mapping[str, Any]) -> Verdict:
    """One ``GET /internal/v1/recovery-plans`` item wrapping a ``recovery_plan``."""
    if not isinstance(item, dict):
        return ["item is not an object"], []
    body = cast("dict[str, Any]", item)
    problems: list[str] = []
    if body.get("contract") != "scheduler.recovery-plan.v1":
        problems.append("item names a different contract")
    if body.get("authority") != "CANDIDATE_ONLY":
        problems.append("item claims an authority other than CANDIDATE_ONLY")
    for key, value in PROBE_CONTEXT.items():
        if body.get(key) != value:
            problems.append(f"item is bound to a different {key}")
    plan = body.get("recovery_plan")
    problems += [f"recovery_plan {e}" for e in schema_errors(schema, plan)]
    if isinstance(plan, dict):
        wire = cast("dict[str, Any]", plan)
        if wire.get("world_id") != PROBE_CONTEXT["world_id"]:
            problems.append("recovery_plan is bound to a different world")
        if body.get("plan_id") != wire.get("recovery_plan_id"):
            problems.append("item plan_id differs from the plan's own identity")
        if body.get("plan_digest") != wire.get("content_digest"):
            problems.append("item plan_digest differs from the plan's own digest")
    return problems, []


def _instance_evidence(item: object, schema: Mapping[str, Any]) -> Verdict:
    """The bare ``scheduler.schedule-validation-evidence.v1`` payload.

    Its ``source_binding`` world/run/branch are null when no canonical producer
    supplied them (contract semantics: null is *unavailable*). Such an instance is
    schema-valid but is not shown to belong to the queried context, so it is
    unproven, never a PASS. A different non-null value is a violation.
    """
    problems = [f"evidence {e}" for e in schema_errors(schema, item)]
    unproven: list[str] = []
    if isinstance(item, dict):
        binding = cast("dict[str, Any]", item).get("source_binding")
        bound = cast("dict[str, Any]", binding) if isinstance(binding, dict) else {}
        for key, value in PROBE_CONTEXT.items():
            found = bound.get(key)
            if found is None:
                unproven.append(key)
            elif found != value:
                problems.append(f"evidence is bound to a different {key}")
    return problems, unproven


BOUNDARIES: Mapping[str, tuple[Boundary, Callable[..., Verdict]]] = {
    "scheduler_planner": (
        Boundary(
            "scheduler_planner",
            "scheduler.recovery-plan.v1",
            "/internal/v1/recovery-plans",
            "scheduler:dispatch-facts:read",
            "a scheduler fact-reader client",
        ),
        _instance_plan,
    ),
    "plan_validator": (
        Boundary(
            "plan_validator",
            "scheduler.schedule-validation-evidence.v1",
            "/internal/v1/schedule-validation-evidence",
            "validator:schedule-evidence:read",
            "an allowed validator reader client",
        ),
        _instance_evidence,
    ),
}


@dataclass(frozen=True)
class _Reply:
    status: int
    body: bytes


class _Unreachable(Exception):
    pass


def _get(url: str, token: str | None) -> _Reply:
    """One GET, answered completely within ``PROBE_TIMEOUT_S`` or ``_Unreachable``.

    A socket timeout bounds each read only, so a peer that drips bytes never trips it:
    the exchange runs on a worker that is abandoned at the deadline, and its socket is
    shut down. ``http.client`` follows no redirect and reads no proxy variable, so the
    token only ever goes to the bound host.
    """
    parts = urllib.parse.urlsplit(url)
    connection_type = (
        http.client.HTTPSConnection
        if parts.scheme == "https"
        else http.client.HTTPConnection
    )
    target = f"{parts.path}?{parts.query}" if parts.query else parts.path
    headers = {"Accept": "application/json", "Connection": "close"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    abandoned = threading.Event()
    opened: list[socket.socket] = []
    replies: list[_Reply] = []

    def exchange() -> None:
        try:
            connection = connection_type(parts.netloc, timeout=PROBE_TIMEOUT_S)
            try:
                connection.connect()
                connected = connection.sock
                if connected is None:
                    return
                opened.append(connected)
                if abandoned.is_set():
                    return
                connection.request(method="GET", url=target, headers=headers)
                with connection.getresponse() as response:
                    body = response.read(MAX_BODY_BYTES + 1)
                    # A sized read returns a short body silently on an early hang-up.
                    if len(body) > MAX_BODY_BYTES or not response.length:
                        replies.append(_Reply(response.status, body))
            finally:
                connection.close()
        except (OSError, ValueError, http.client.HTTPException):
            return  # no reply is recorded: unreachable

    worker = threading.Thread(target=exchange, name=PROBE_THREAD, daemon=True)
    worker.start()
    worker.join(PROBE_TIMEOUT_S)
    if worker.is_alive():
        abandoned.set()
        for connected in opened:
            with contextlib.suppress(OSError):
                # The TCP socket only: SSLSocket.shutdown would first drop its TLS
                # state under a worker that may still be writing.
                socket.socket.shutdown(connected, socket.SHUT_RDWR)
        raise _Unreachable
    if not replies:
        raise _Unreachable
    return replies[0]


def _json(reply: _Reply) -> Any | None:
    if len(reply.body) > MAX_BODY_BYTES:
        return None
    try:
        return json.loads(reply.body)
    except (ValueError, RecursionError):  # malformed, or nested too deeply to read
        return None


def _base_url(endpoint: str) -> str | None:
    """The endpoint without a trailing slash, or None if it is not a plain base URL."""
    match = _BASE_URL.fullmatch(endpoint)
    if match is None:
        return None
    if match["port"] is not None and not 0 < int(match["port"]) <= 65535:
        return None
    if match["v6"] is not None:
        try:
            ipaddress.IPv6Address(match["v6"])
        except ValueError:
            return None
    return endpoint.rstrip("/")


def _registered_schema(root: Path, contract: str) -> dict[str, Any] | str:
    """The registered output schema, or why it cannot be trusted."""
    registry = root / "packages" / "contracts" / "registry"
    try:
        ref = read_json(registry / f"{contract}.json")["output_schema"]
        path = root / ref["path"]
        if sha256(path.read_bytes()) != ref["sha256"]:
            return "the registered schema does not match its registered digest"
        return read_json(path)
    except Exception as error:  # unreadable or malformed registry: never trusted
        return f"the registered contract cannot be read ({type(error).__name__})"


def _probe(
    root: Path,
    boundary: Boundary,
    check: Callable[..., Verdict],
    binding: Mapping[str, Any],
) -> tuple[Status, str]:
    reference = binding["credential_ref"]
    if reference is None:
        return (
            Status.UNAVAILABLE,
            f"no credential_ref is bound; the published read needs a bearer service "
            f"token of {boundary.clients} with exactly scope {boundary.scope}",
        )
    token = os.environ.get(reference, "").strip()
    if not token:
        return (
            Status.UNAVAILABLE,
            "credential_ref names an environment variable that is not set",
        )
    if not _TOKEN.match(token):
        return Status.UNAVAILABLE, "the bound credential is not a bearer token"
    base = _base_url(str(binding["endpoint"]))
    if base is None:
        return Status.FAIL, "the bound endpoint is not a plain http(s) base URL"
    schema = _registered_schema(root, boundary.contract)
    if isinstance(schema, str):
        return Status.FAIL, schema

    query = urllib.parse.urlencode({**PROBE_CONTEXT, "limit": PROBE_LIMIT})
    url = f"{base}{boundary.list_path}?{query}"
    # The token is sent last: only to an endpoint that has proven the bound identity
    # and has shown that it refuses an anonymous read.
    try:
        health = _get(f"{base}/healthz", None)
        if health.status >= 500:
            return Status.UNAVAILABLE, "the producer reports itself unavailable"
        document = _json(health)
        if health.status != 200 or not isinstance(document, dict):
            return Status.FAIL, "/healthz is not the published liveness answer"
        served = cast("dict[str, Any]", document).get("service")
        if served != binding["identity"]:
            return Status.FAIL, "the endpoint serves another identity than bound"
        anonymous = _get(url, None)
        if anonymous.status >= 500:
            return Status.UNAVAILABLE, "the producer cannot answer an anonymous read"
        if anonymous.status != 401:
            return Status.FAIL, "an anonymous read was not refused with 401"
        scoped = _get(url, token)
    except _Unreachable:
        return (
            Status.UNAVAILABLE,
            "the bound endpoint gave no complete HTTP answer in time",
        )

    if scoped.status in {401, 403}:
        return (
            Status.UNAVAILABLE,
            f"the bound credential was refused; it must be {boundary.clients} "
            f"with exactly scope {boundary.scope}",
        )
    if scoped.status >= 500:
        return Status.UNAVAILABLE, "the producer reports itself unavailable"
    envelope = _json(scoped)
    if scoped.status != 200 or not isinstance(envelope, dict):
        return Status.FAIL, "the read did not return the published envelope"
    body = cast("dict[str, Any]", envelope)
    items = body.get("items")
    if set(body) != {"items"} or not isinstance(items, list):
        return Status.FAIL, "the response is not exactly {items: [...]}"
    listed = cast("list[Any]", items)
    if len(listed) > PROBE_LIMIT:
        return Status.FAIL, "the producer ignored the requested limit"
    try:
        verdicts = [check(item, schema) for item in listed]
    except RecursionError:
        return (
            Status.FAIL,
            f"{boundary.contract}: an item is nested too deeply to validate",
        )
    problems = [p for violations, _ in verdicts for p in violations]
    if problems:
        return Status.FAIL, f"{boundary.contract}: " + "; ".join(problems[:4])
    unproven = sorted({k for _, missing in verdicts for k in missing})
    if unproven:
        # Fail closed: a schema-valid instance that carries no value for the queried
        # context (null = unavailable) is not shown to belong to it.
        return (
            Status.UNAVAILABLE,
            f"{boundary.contract}: a returned instance is not bound to the queried "
            f"context ({', '.join(unproven)} unavailable in the instance), so it is "
            "not proven to belong to it",
        )
    caveat = (
        ""
        if listed
        else "; nothing is stored for the probe context, so the response contract "
        "itself was not exercised"
    )
    return (
        Status.PASS,
        f"GET {boundary.list_path}: bound identity, anonymous read refused (401), "
        f"scoped read returned the published envelope, {len(listed)} "
        f"{boundary.contract} instance(s) validated{caveat}",
    )


def build_probes(root: Path) -> dict[str, Probe]:
    """Probes that validate against the contracts registered in checkout ``root``."""

    def make(boundary: Boundary, check: Callable[..., Verdict]) -> Probe:
        def probe(_: Producer, binding: Mapping[str, Any]) -> tuple[Status, str]:
            return _probe(root, boundary, check, binding)

        return probe

    return {
        capability: make(boundary, check)
        for capability, (boundary, check) in BOUNDARIES.items()
    }
