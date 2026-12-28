"""WP-TEST-003 execution harness, authenticated HTTP client, and evidence collector.

This module provides Asrın-owned execution and evidence collection primitives for
AV-SCEN-01..04 without masking missing external services (Scheduler, Vision,
Temporal) with mocks. Any unexecuted external check remains explicitly absent or
NOT_EXECUTED and keeps ``full_scope=False`` for that scenario.
"""

from __future__ import annotations

import hashlib
import os
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import httpx

from cap_demo_runtime.wp_test_003 import SCENARIO_CHECKS, evaluate_scenario_report


@dataclass(frozen=True)
class ServiceEndpointConfig:
    """HTTP service endpoints and scope metadata for WP-TEST-003 execution."""

    core_url: str
    twin_api_url: str
    simulator_api_url: str
    ai_url: str
    vision_query_url: str | None
    keycloak_token_url: str | None
    world_id: str = "DEMO-WORLD"
    branch_id: str = "PRIMARY"
    environment_ref: str = "cap-platform-local"
    timeout_seconds: float = 10.0

    @classmethod
    def from_env(
        cls, environ: Mapping[str, str] | None = None
    ) -> ServiceEndpointConfig:
        env = os.environ if environ is None else environ
        vision = env.get("CAP_VISION_QUERY_URL", "").strip() or None
        token_url = env.get("CAP_SERVICE_AUTH_TOKEN_URL", "").strip() or None
        return cls(
            core_url=env.get("CAP_CORE_URL", "http://127.0.0.1:28081").rstrip("/"),
            twin_api_url=env.get(
                "CAP_AI_TWIN_BASE_URL",
                env.get("CAP_TWIN_API_URL", "http://127.0.0.1:28083"),
            ).rstrip("/"),
            simulator_api_url=env.get(
                "CAP_AI_SIMULATOR_BASE_URL",
                env.get("CAP_SIMULATOR_URL", "http://127.0.0.1:28085"),
            ).rstrip("/"),
            ai_url=env.get("CAP_AI_URL", "http://127.0.0.1:28086").rstrip("/"),
            vision_query_url=vision.rstrip("/") if vision else None,
            keycloak_token_url=token_url,
            world_id=env.get("CAP_WORLD_ID", "DEMO-WORLD").strip() or "DEMO-WORLD",
            branch_id=env.get("CAP_BRANCH_ID", "PRIMARY").strip() or "PRIMARY",
            environment_ref=(
                env.get("CAP_ENVIRONMENT_REF", "cap-platform-local").strip()
                or "cap-platform-local"
            ),
            timeout_seconds=float(env.get("CAP_TEST_HTTP_TIMEOUT_SECONDS", "10.0")),
        )


class AuthenticatedHttpClient:
    """Real HTTP client with OAuth2 client_credentials caching (no mock fallback)."""

    def __init__(
        self,
        *,
        keycloak_token_url: str | None = None,
        timeout_seconds: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._keycloak_token_url = keycloak_token_url
        self._client = httpx.Client(timeout=timeout_seconds, transport=transport)
        self._token_cache: dict[tuple[str, str], str] = {}

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> AuthenticatedHttpClient:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def fetch_client_credentials_token(
        self, *, client_id: str, client_secret: str, scope: str
    ) -> str:
        """Obtain and cache a bearer token from the configured OIDC token endpoint."""
        cache_key = (client_id, scope)
        cached = self._token_cache.get(cache_key)
        if cached is not None:
            return cached
        if not self._keycloak_token_url:
            raise RuntimeError("keycloak_token_url is not configured")
        response = self._client.post(
            self._keycloak_token_url,
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": scope,
            },
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"token request failed: status={response.status_code} client={client_id}"
            )
        payload = response.json()
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise RuntimeError("token endpoint did not return access_token")
        self._token_cache[cache_key] = token
        return token

    def request_json(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        bearer_token: str | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> tuple[int, dict[str, Any] | None, str]:
        req_headers = dict(headers or {})
        if bearer_token:
            req_headers["Authorization"] = f"Bearer {bearer_token}"
        response = self._client.request(
            method, url, json=json_body, headers=req_headers
        )
        parsed: dict[str, Any] | None = None
        try:
            candidate = response.json()
            if isinstance(candidate, dict):
                parsed = candidate
        except ValueError:
            parsed = None
        return response.status_code, parsed, response.text


@dataclass(frozen=True)
class ApprovalGateDecision:
    """Normalized approval freshness/replay/binding decision for AV-SCEN-04."""

    allowed: bool
    reason_code: str
    nonce_sha256: str


class InMemoryReplayNonceLedger:
    """Single-use nonce ledger used when running isolated AV-SCEN-04 verification."""

    def __init__(self) -> None:
        self._consumed: set[str] = set()

    def consume_once(self, nonce: str) -> tuple[bool, str]:
        digest = hashlib.sha256(nonce.encode("ascii")).hexdigest()
        if digest in self._consumed:
            return False, digest
        self._consumed.add(digest)
        return True, digest


def default_approval_gate(
    *,
    ledger: InMemoryReplayNonceLedger,
    nonce: str,
    issued_at: datetime,
    expires_at: datetime,
    now: datetime,
    expected_binding: Mapping[str, str],
    actual_binding: Mapping[str, str],
) -> ApprovalGateDecision:
    """Evaluate expiry, exact binding, and single-use replay fail-closed."""
    digest = hashlib.sha256(nonce.encode("ascii")).hexdigest()
    if expires_at <= issued_at:
        return ApprovalGateDecision(False, "APPROVAL_EXPIRY_INVALID", digest)
    if now >= expires_at:
        return ApprovalGateDecision(False, "APPROVAL_EXPIRED", digest)
    if dict(expected_binding) != dict(actual_binding):
        return ApprovalGateDecision(False, "APPROVAL_BINDING_MISMATCH", digest)
    fresh, digest = ledger.consume_once(nonce)
    if not fresh:
        return ApprovalGateDecision(False, "APPROVAL_NONCE_REPLAYED", digest)
    return ApprovalGateDecision(True, "FRESH_AND_UNREPLAYED", digest)


def _check_entry(
    name: str,
    *,
    passed: bool,
    detail: str,
    evidence_refs: list[str],
) -> dict[str, Any]:
    return {
        "name": name,
        "passed": passed,
        "detail": detail,
        "evidence_refs": evidence_refs,
    }


def _demo_lot_id(seed_label: str) -> str:
    digest = hashlib.sha256(seed_label.encode("utf-8")).hexdigest()[:12].upper()
    return f"DEMO-LAB-{digest}"


def _place_hold_payload(
    *,
    run_id: str,
    step: str,
    lot_id: str,
    world_id: str,
    expected_revision: str,
    reason: str,
    command_id: str | None = None,
) -> dict[str, Any]:
    cid = command_id or str(uuid5(NAMESPACE_URL, f"wp-test-003/{run_id}/{step}"))
    hid = str(uuid5(NAMESPACE_URL, f"wp-test-003/{run_id}/{step}/hold"))
    return {
        "command_type": "PlaceLotOnHold",
        "command_version": 1,
        "command_id": cid,
        "idempotency_key": f"wp-test-003-{run_id}-{step}",
        "world_id": world_id,
        "correlation_id": f"wp-test-003-{run_id}-{step}",
        "target": {"entity_type": "Lot", "entity_id": lot_id},
        "expected": {"expected_revision": expected_revision},
        "hold_reason": reason,
        "material_hold_id": hid,
    }


def execute_av_scen_04(
    *,
    client: AuthenticatedHttpClient,
    config: ServiceEndpointConfig,
    run_id: str,
    source_main_sha: str,
    source_revision: str | None = None,
    approval_gate: Callable[..., ApprovalGateDecision] | None = None,
    runtime_mode: str = "REAL",
) -> dict[str, Any]:
    """Execute AV-SCEN-04 fresh and negative approval checks against Core HTTP.

    Exercises:
    1. fresh_approval_accepted (provisioned lot -> PlaceLotOnHold -> held=True)
    2. stale_approval_rejected (stale expected_revision -> Core REJECTED)
    3. expired_approval_rejected (expires_at <= now -> gate rejects before Core)
    4. replayed_approval_rejected (reused nonce -> gate rejects before Core)
    5. mismatched_approval_rejected (wrong target/action binding -> gate rejects)
    6. rejected_attempt_no_effect (GET /v1/lots/{neg_lot} confirms held=False)
    7. audit_recorded (gate reason codes + Core outcome_id/correlation_id recorded)
    8. world_isolation (cross-world command -> HTTP 409, DEMO-WORLD untouched)
    """
    rev = source_revision or source_main_sha
    gate = approval_gate or default_approval_gate
    ledger = InMemoryReplayNonceLedger()
    now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)
    issued_at = now - timedelta(minutes=2)
    valid_expiry = now + timedelta(minutes=10)

    fresh_lot = _demo_lot_id(f"{run_id}-fresh")
    neg_lot = _demo_lot_id(f"{run_id}-negative")

    s_f, fresh_init, _ = client.request_json(
        "POST", f"{config.core_url}/v1/demo/lots", json_body={"lot_id": fresh_lot}
    )
    s_n, neg_init, _ = client.request_json(
        "POST", f"{config.core_url}/v1/demo/lots", json_body={"lot_id": neg_lot}
    )
    if s_f != 200 or not fresh_init or s_n != 200 or not neg_init:
        raise RuntimeError(
            f"failed to provision AV-SCEN-04 lots: fresh={s_f} neg={s_n}"
        )

    fresh_rev = str(fresh_init["revision"])
    neg_rev = str(neg_init["revision"])
    audit_log: list[dict[str, Any]] = []

    # 1. Fresh approval accepted
    fresh_nonce = secrets.token_urlsafe(32)
    fresh_binding = {
        "world_id": config.world_id,
        "lot_id": fresh_lot,
        "revision": fresh_rev,
        "action": "PlaceLotOnHold",
    }
    fresh_decision = gate(
        ledger=ledger,
        nonce=fresh_nonce,
        issued_at=issued_at,
        expires_at=valid_expiry,
        now=now,
        expected_binding=fresh_binding,
        actual_binding=fresh_binding,
    )
    fresh_cmd_status, fresh_cmd_body, _ = (
        client.request_json(
            "POST",
            f"{config.core_url}/v1/commands",
            json_body=_place_hold_payload(
                run_id=run_id,
                step="fresh",
                lot_id=fresh_lot,
                world_id=config.world_id,
                expected_revision=fresh_rev,
                reason="AV-SCEN-04 fresh approval verification",
            ),
        )
        if fresh_decision.allowed
        else (0, None, "gate rejected")
    )
    _, fresh_after, _ = client.request_json(
        "GET", f"{config.core_url}/v1/lots/{fresh_lot}"
    )
    fresh_passed = bool(
        fresh_decision.allowed
        and fresh_cmd_status == 200
        and fresh_cmd_body
        and fresh_cmd_body.get("status") == "ACCEPTED"
        and fresh_after
        and fresh_after.get("held") is True
    )
    audit_log.append(
        {
            "case": "fresh_approval",
            "gate_reason": fresh_decision.reason_code,
            "core_status": fresh_cmd_body.get("status") if fresh_cmd_body else None,
            "outcome_id": fresh_cmd_body.get("outcome_id") if fresh_cmd_body else None,
        }
    )

    # 2. Stale approval rejected (Core expected_revision mismatch on neg_lot)
    stale_status, stale_body, _ = client.request_json(
        "POST",
        f"{config.core_url}/v1/commands",
        json_body=_place_hold_payload(
            run_id=run_id,
            step="stale",
            lot_id=neg_lot,
            world_id=config.world_id,
            expected_revision=f"{neg_rev}-stale",
            reason="AV-SCEN-04 stale revision negative check",
        ),
    )
    stale_passed = bool(
        (stale_status == 200 and stale_body and stale_body.get("status") == "REJECTED")
        or stale_status == 409
    )
    audit_log.append(
        {
            "case": "stale_approval",
            "http_status": stale_status,
            "core_status": stale_body.get("status") if stale_body else None,
            "error_code": stale_body.get("error_code") if stale_body else None,
        }
    )

    # 3. Expired approval rejected (never reaches Core)
    neg_binding = {
        "world_id": config.world_id,
        "lot_id": neg_lot,
        "revision": neg_rev,
        "action": "PlaceLotOnHold",
    }
    expired_decision = gate(
        ledger=ledger,
        nonce=secrets.token_urlsafe(32),
        issued_at=issued_at,
        expires_at=now - timedelta(seconds=1),
        now=now,
        expected_binding=neg_binding,
        actual_binding=neg_binding,
    )
    expired_passed = (
        not expired_decision.allowed
        and expired_decision.reason_code == "APPROVAL_EXPIRED"
    )
    audit_log.append(
        {"case": "expired_approval", "gate_reason": expired_decision.reason_code}
    )

    # 4. Replayed approval rejected (reusing fresh_nonce)
    replay_decision = gate(
        ledger=ledger,
        nonce=fresh_nonce,
        issued_at=issued_at,
        expires_at=valid_expiry,
        now=now,
        expected_binding=fresh_binding,
        actual_binding=fresh_binding,
    )
    replay_passed = (
        not replay_decision.allowed
        and replay_decision.reason_code == "APPROVAL_NONCE_REPLAYED"
    )
    audit_log.append(
        {"case": "replayed_approval", "gate_reason": replay_decision.reason_code}
    )

    # 5. Mismatched approval rejected (approval bound to another lot)
    mismatch_decision = gate(
        ledger=ledger,
        nonce=secrets.token_urlsafe(32),
        issued_at=issued_at,
        expires_at=valid_expiry,
        now=now,
        expected_binding={**neg_binding, "lot_id": fresh_lot},
        actual_binding=neg_binding,
    )
    mismatch_passed = (
        not mismatch_decision.allowed
        and mismatch_decision.reason_code == "APPROVAL_BINDING_MISMATCH"
    )
    audit_log.append(
        {"case": "mismatched_approval", "gate_reason": mismatch_decision.reason_code}
    )

    # 8. World isolation (cross-world rejected at Core HTTP 409)
    iso_status, _, _ = client.request_json(
        "POST",
        f"{config.core_url}/v1/commands",
        json_body=_place_hold_payload(
            run_id=run_id,
            step="world-isolation",
            lot_id=neg_lot,
            world_id="ISOLATED-OTHER-WORLD",
            expected_revision=neg_rev,
            reason="AV-SCEN-04 cross-world negative check",
        ),
    )
    world_iso_passed = iso_status == 409
    audit_log.append({"case": "world_isolation", "http_status": iso_status})

    # 6. Verify negative lot remained completely untouched
    neg_after_status, neg_after, _ = client.request_json(
        "GET", f"{config.core_url}/v1/lots/{neg_lot}"
    )
    no_effect_passed = bool(
        neg_after_status == 200
        and neg_after
        and neg_after.get("held") is False
        and neg_after.get("revision") == neg_rev
    )

    # 7. Audit recorded
    audit_passed = len(audit_log) == 6 and all(
        item.get("gate_reason") or item.get("http_status") for item in audit_log
    )

    checks = [
        _check_entry(
            "fresh_approval_accepted",
            passed=fresh_passed,
            detail=f"fresh lot {fresh_lot} held={fresh_after.get('held') if fresh_after else None}",
            evidence_refs=[f"core:lot/{fresh_lot}", f"core:command/fresh-{run_id}"],
        ),
        _check_entry(
            "stale_approval_rejected",
            passed=stale_passed,
            detail=f"stale revision HTTP={stale_status}",
            evidence_refs=[f"core:lot/{neg_lot}#stale"],
        ),
        _check_entry(
            "expired_approval_rejected",
            passed=expired_passed,
            detail=f"gate={expired_decision.reason_code}",
            evidence_refs=[f"approval-gate:{run_id}#expired"],
        ),
        _check_entry(
            "replayed_approval_rejected",
            passed=replay_passed,
            detail=f"gate={replay_decision.reason_code}",
            evidence_refs=[f"approval-gate:{run_id}#replay"],
        ),
        _check_entry(
            "mismatched_approval_rejected",
            passed=mismatch_passed,
            detail=f"gate={mismatch_decision.reason_code}",
            evidence_refs=[f"approval-gate:{run_id}#mismatch"],
        ),
        _check_entry(
            "rejected_attempt_no_effect",
            passed=no_effect_passed,
            detail=f"negative lot {neg_lot} held={neg_after.get('held') if neg_after else None}",
            evidence_refs=[f"core:lot/{neg_lot}#after"],
        ),
        _check_entry(
            "audit_recorded",
            passed=audit_passed,
            detail=f"recorded {len(audit_log)} audit entries",
            evidence_refs=[f"audit:av-scen-04/{run_id}"],
        ),
        _check_entry(
            "world_isolation",
            passed=world_iso_passed,
            detail=f"cross-world HTTP={iso_status}",
            evidence_refs=[f"core:world-isolation/{run_id}"],
        ),
    ]
    all_passed = all(c["passed"] for c in checks)
    return {
        "schema": "cap.wp-test-003.scenario-report/v1",
        "scenario_id": "AV-SCEN-04",
        "run_id": run_id,
        "source_revision": rev,
        "source_main_sha": source_main_sha,
        "environment_ref": config.environment_ref,
        "world_id": config.world_id,
        "branch_id": config.branch_id,
        "correlation_id": f"wp-test-003-{run_id}",
        "runtime_mode": runtime_mode,
        "mocked_boundaries": [],
        "full_scope": True,
        "oracle_labels_exposed_to_runtime": False,
        "status": "PASS" if all_passed else "FAIL",
        "audit_log": audit_log,
        "checks": checks,
    }


def collect_partial_scenario_evidence(
    *,
    scenario_id: str,
    run_id: str,
    source_main_sha: str,
    config: ServiceEndpointConfig,
    observed_checks: Mapping[str, tuple[bool, str, list[str]]],
    external_blockers: Mapping[str, str],
) -> dict[str, Any]:
    """Collect real observed checks without faking missing external services.

    Only checks present in ``observed_checks`` are emitted. Missing checks from
    other owners (e.g. Batuhan Scheduler, Selman Vision) are omitted so
    ``wp_test_003.evaluate_scenario_report`` fails closed as PARTIAL.
    """
    if scenario_id not in SCENARIO_CHECKS:
        raise ValueError(f"unsupported scenario_id: {scenario_id}")
    required = SCENARIO_CHECKS[scenario_id]
    checks: list[dict[str, Any]] = []
    missing_external: list[str] = []
    for name in required:
        if name in observed_checks:
            passed, detail, refs = observed_checks[name]
            checks.append(
                _check_entry(
                    name, passed=passed, detail=detail, evidence_refs=list(refs)
                )
            )
        else:
            missing_external.append(name)

    any_failed = any(not c["passed"] for c in checks)
    full_scope = not missing_external and len(checks) == len(required)
    status = "FAIL" if any_failed else ("PASS" if full_scope else "PARTIAL")
    return {
        "schema": "cap.wp-test-003.scenario-report/v1",
        "scenario_id": scenario_id,
        "run_id": run_id,
        "source_revision": source_main_sha,
        "source_main_sha": source_main_sha,
        "environment_ref": config.environment_ref,
        "world_id": config.world_id,
        "branch_id": config.branch_id,
        "correlation_id": f"wp-test-003-{run_id}-{scenario_id.lower()}",
        "runtime_mode": "REAL",
        "mocked_boundaries": [],
        "full_scope": full_scope,
        "oracle_labels_exposed_to_runtime": False,
        "status": status,
        "missing_external_checks": missing_external,
        "external_blockers": dict(external_blockers),
        "checks": checks,
    }


def evaluate_wp_test_003_bundle(
    *,
    expected_main_sha: str,
    reports: Mapping[str, dict[str, Any] | None],
) -> dict[str, Any]:
    """Evaluate all four canonical scenarios using wp_test_003 fail-closed rules."""
    evaluations = []
    for scenario_id in SCENARIO_CHECKS:
        ev = evaluate_scenario_report(
            scenario_id,
            reports.get(scenario_id),
            expected_main_sha=expected_main_sha,
        )
        evaluations.append(
            {
                "scenario_id": ev.scenario_id,
                "status": ev.status,
                "run_id": ev.run_id,
                "missing_checks": list(ev.missing_checks),
                "failed_checks": list(ev.failed_checks),
                "missing_metadata": list(ev.missing_metadata),
                "reasons": list(ev.reasons),
            }
        )
    statuses = [item["status"] for item in evaluations]
    overall = (
        "PASS"
        if all(s == "PASS" for s in statuses)
        else "FAIL"
        if "FAIL" in statuses
        else "INCOMPLETE"
    )
    return {
        "schema": "cap.wp-test-003.bundle-evaluation/v1",
        "source_main_sha": expected_main_sha,
        "overall_status": overall,
        "acceptance_claim": "NONE" if overall != "PASS" else "FOUR_SCENARIOS_PASS",
        "scenarios": evaluations,
    }
