"""Core HTTP adapters for Automation Durable Effect Ledger (WP-AUTO-002)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx
from automation.model import ActionBinding, SubmitOutcome, SubmitStatus
from automation.outcome import CoreEffectFact, EffectRequest
from automation.submission import ReconciliationFact


class HttpCoreCommandSubmitter:
    """Submit validated PlaceLotOnHold commands to Manufacturing Core."""

    def __init__(
        self,
        base_url: str,
        *,
        http_client: httpx.Client | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = http_client or httpx.Client(timeout=10.0)
        self._headers = dict(headers or {})

    def submit(self, command: Mapping[str, Any]) -> SubmitOutcome:
        cmd_payload = command.get("command", command)
        if (
            not isinstance(cmd_payload, Mapping)
            or cmd_payload.get("command_type") != "PlaceLotOnHold"
        ):
            raise ValueError(
                "only PlaceLotOnHold is enabled on HttpCoreCommandSubmitter"
            )
        response = self._client.post(
            f"{self._base_url}/v1/commands",
            json=dict(command),
            headers=self._headers,
        )
        if response.status_code >= 500:
            raise RuntimeError(f"core command endpoint returned {response.status_code}")
        data = response.json()
        if response.status_code >= 400:
            return SubmitOutcome(
                SubmitStatus.REJECTED,
                str(
                    data.get("outcome_id")
                    or data.get("detail")
                    or f"HTTP_{response.status_code}"
                ),
            )
        raw_status = str(data.get("status") or "ACCEPTED").upper()
        status = (
            SubmitStatus.ACCEPTED if raw_status == "ACCEPTED" else SubmitStatus.REJECTED
        )
        return SubmitOutcome(status, str(data.get("outcome_id") or ""))


class HttpCoreEffectReader:
    """Read authoritative Core command outcomes for pre-send check and reconciliation."""

    def __init__(
        self,
        base_url: str,
        *,
        http_client: httpx.Client | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client = http_client or httpx.Client(timeout=10.0)
        self._headers = dict(headers or {})

    def _fetch_effect_raw(
        self, *, world_id: str, command_id: str
    ) -> dict[str, Any] | None:
        response = self._client.get(
            f"{self._base_url}/internal/v1/effects/{command_id}",
            params={"world_id": world_id},
            headers=self._headers,
        )
        if response.status_code != 200:
            return None
        data = response.json()
        return data if isinstance(data, dict) else None

    def find(self, request: EffectRequest) -> CoreEffectFact | None:
        data = self._fetch_effect_raw(
            world_id=request.world_id, command_id=request.command_id
        )
        if data is None:
            return None
        status = str(data.get("status") or "")
        if status == "NOT_FOUND" or not data.get("event_id"):
            return CoreEffectFact(status="NOT_FOUND")
        return CoreEffectFact(
            status="FOUND",
            event_id=str(data["event_id"]),
            event_type=str(data.get("event_type") or "production.lot-held"),
            schema_version=int(data.get("schema_version") or 1),
            world_id=str(data["world_id"]),
            causation_id=str(data.get("causation_id") or data["command_id"]),
            aggregate_type=str(data.get("aggregate_type") or data["target_type"]),
            aggregate_id=str(data.get("aggregate_id") or data["target_id"]),
            lot_id=str(data.get("lot_id") or data["target_id"]),
            material_hold_id=(
                None
                if data.get("material_hold_id") is None
                else str(data["material_hold_id"])
            ),
            reason=None if data.get("reason") is None else str(data["reason"]),
            command_id=str(data["command_id"]),
            idempotency_key=str(data["idempotency_key"]),
            command_digest=(
                None
                if data.get("command_digest") is None
                else str(data["command_digest"])
            ),
            command_type=str(data["command_type"]),
        )

    def lookup(
        self, binding: ActionBinding, command_id: str, idempotency_key: str
    ) -> ReconciliationFact | None:
        data = self._fetch_effect_raw(world_id=binding.world_id, command_id=command_id)
        if data is None:
            return None
        status_raw = str(data.get("status") or "")
        if status_raw == "NOT_FOUND":
            return ReconciliationFact(
                world_id=binding.world_id,
                command_id=command_id,
                idempotency_key=idempotency_key,
                command_digest=binding.command_digest,
                status="UNKNOWN",
                outcome_id=None,
            )
        status = (
            SubmitStatus.ACCEPTED.value
            if status_raw == "ACCEPTED"
            else SubmitStatus.REJECTED.value
        )
        return ReconciliationFact(
            world_id=str(data["world_id"]),
            command_id=str(data["command_id"]),
            idempotency_key=str(data["idempotency_key"]),
            command_digest=str(data.get("command_digest") or binding.command_digest),
            status=status,
            outcome_id=(
                None if data.get("outcome_id") is None else str(data["outcome_id"])
            ),
        )
