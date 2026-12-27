"""Real Keycloak and AI service checks for exact AgentRun actor binding."""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from cap_service_auth import ActorContextSigner

pytestmark = pytest.mark.integration

AI_AUDIENCE = "ai-intelligence-service"
AI_CREATE_SCOPE = "ai:agent-run:create"
AI_READ_SCOPE = "ai:agent-run:read"
TRACEPARENT = "00-0123456789abcdef0123456789abcdef-0123456789abcdef-01"


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.fail(f"{name} must come from infra/compose/stack.sh env")
    return value


def issue_bff_token(scope: str) -> dict[str, Any]:
    form = {
        "grant_type": "client_credentials",
        "client_id": required("CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_ID"),
        "client_secret": required("CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET"),
        "scope": scope,
    }
    request = urllib.request.Request(
        f"{required('CAP_KEYCLOAK_URL')}/realms/{required('CAP_KEYCLOAK_REALM')}"
        "/protocol/openid-connect/token",
        data=urllib.parse.urlencode(form).encode(),
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Host": "keycloak:8080",
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        assert response.status == 200
        return json.loads(response.read())


def token_claims(token: str) -> dict[str, Any]:
    segments = token.split(".")
    assert len(segments) == 3
    payload = segments[1] + "=" * (-len(segments[1]) % 4)
    claims = json.loads(base64.urlsafe_b64decode(payload))
    assert isinstance(claims, dict)
    return claims


def actor_signer() -> ActorContextSigner:
    state_dir = Path(
        os.environ.get(
            "CAP_PLATFORM_STATE_DIR", str(Path.home() / ".local/state/cap-platform")
        )
    )
    key_path = state_dir / "actor-context-private.pem"
    if not key_path.is_file():
        pytest.fail("the isolated BFF actor signing key is unavailable")
    return ActorContextSigner(
        issuer="operations-bff",
        idp_issuer="http://keycloak:8080/realms/cap-platform",
        private_key=key_path.read_bytes(),
    )


def actor_assertion(*, signer: ActorContextSigner, context: dict[str, str]) -> str:
    now = datetime.now(UTC)
    return signer.issue(
        subject="campaign-14-integration-actor",
        roles=("operator",),
        authenticated_at=now - timedelta(seconds=1),
        audience=AI_AUDIENCE,
        world_id=context["world_id"],
        run_id=context["run_id"],
        branch_id=context["branch_id"],
        correlation_id=context["correlation_id"],
        now=now,
    )


def request_json(
    url: str,
    *,
    method: str,
    token: str,
    assertion: str,
    body: dict[str, Any] | None = None,
    correlation_id: str | None = None,
) -> tuple[int, dict[str, Any]]:
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Cap-Actor-Context": assertion,
        "traceparent": TRACEPARENT,
        "Content-Type": "application/json",
    }
    if correlation_id is not None:
        headers["X-Correlation-ID"] = correlation_id
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_agent_run_read_is_bound_to_real_actor_world_run_and_branch() -> None:
    create_token = issue_bff_token(AI_CREATE_SCOPE)
    create_claims = token_claims(create_token["access_token"])
    assert create_claims["azp"] == "cap-operations-bff"
    audiences = create_claims.get("aud", [])
    if isinstance(audiences, str):
        audiences = [audiences]
    assert AI_AUDIENCE in audiences
    assert create_token.get("scope", "").split() == [AI_CREATE_SCOPE]

    read_token = issue_bff_token(AI_READ_SCOPE)
    read_claims = token_claims(read_token["access_token"])
    assert read_claims["azp"] == "cap-operations-bff"
    read_audiences = read_claims.get("aud", [])
    if isinstance(read_audiences, str):
        read_audiences = [read_audiences]
    assert AI_AUDIENCE in read_audiences
    assert read_token.get("scope", "").split() == [AI_READ_SCOPE]

    context = {
        "world_id": f"C14-WORLD-{uuid4()}",
        "run_id": f"C14-RUN-{uuid4()}",
        "branch_id": f"C14-BRANCH-{uuid4()}",
        "correlation_id": f"C14-CORR-{uuid4()}",
    }
    agent_run_id = str(uuid4())
    invocation = {
        "schema_version": "ai.application-invocation.v1",
        "agent_run_id": agent_run_id,
        **context,
        "idempotency_key": f"c14-{uuid4()}",
        "task_type": "SIGNAL_TRIAGE",
        "input_context": {
            "case_id": f"C14-CASE-{uuid4()}",
            "observations": [
                {"evidence_id": f"C14-OBS-{uuid4()}", "signal": "ANOMALOUS"}
            ],
        },
    }
    signer = actor_signer()
    assertion = actor_assertion(signer=signer, context=context)
    ai_url = os.environ.get("CAP_AI_TEST_URL", "http://127.0.0.1:28086").rstrip("/")
    status, created = request_json(
        f"{ai_url}/v1/agent-runs",
        method="POST",
        token=create_token["access_token"],
        assertion=assertion,
        body=invocation,
    )
    assert status == 200
    assert created["agent_run_id"] == agent_run_id
    assert created["state"] == "COMPLETED"

    read_context = {key: context[key] for key in ("world_id", "run_id", "branch_id")}
    query = urllib.parse.urlencode(read_context)
    read_url = f"{ai_url}/v1/agent-runs/{agent_run_id}?{query}"
    status, readback = request_json(
        read_url,
        method="GET",
        token=read_token["access_token"],
        assertion=assertion,
        correlation_id=context["correlation_id"],
    )
    assert status == 200
    assert readback["agent_run_id"] == agent_run_id

    for field in ("world_id", "run_id", "branch_id"):
        wrong_context = {**read_context, field: f"OTHER-{uuid4()}"}
        wrong_url = (
            f"{ai_url}/v1/agent-runs/{agent_run_id}?"
            f"{urllib.parse.urlencode(wrong_context)}"
        )
        status, denied = request_json(
            wrong_url,
            method="GET",
            token=read_token["access_token"],
            assertion=assertion,
            correlation_id=context["correlation_id"],
        )
        assert status == 403, field
        assert denied["code"] == "AUTHORIZATION_DENIED", field
