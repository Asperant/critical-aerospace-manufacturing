"""Core HTTP adapters for Automation Durable Effect Ledger (WP-AUTO-002)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

import httpx
from automation.model import ActionBinding, SubmitOutcome, SubmitStatus, ident
from automation.outcome import CoreEffectFact, EffectRequest
from automation.submission import ReconciliationFact


def _explicit_not_found(
    data: Mapping[str, Any], *, world_id: str, command_id: str
) -> bool:
    """Core's whole "no such command" answer, for this command, and nothing else."""
    return data == {
        "status": "NOT_FOUND",
        "command_id": command_id,
        "world_id": world_id,
    }


def _core_outcome_id(value: object) -> str | None:
    """``value`` if it is exactly what Core's ``str(outcome_id)`` emits, else None."""
    if not isinstance(value, str):
        return None
    try:
        canonical = str(UUID(value))
    except ValueError:
        return None
    return value if value == canonical else None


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
        # UNRESOLVED keeps the action claimed: it is reconciled, never resent.
        unresolved = SubmitOutcome(SubmitStatus.UNRESOLVED)
        if response.status_code >= 400:
            # Core refuses with an HTTPException before it creates a CommandOutcome,
            # so there is no outcome id. Any other kind of body is not that refusal.
            try:
                refusal = response.json()
            except ValueError:
                return unresolved
            if not isinstance(refusal, dict):
                return unresolved
            return SubmitOutcome(SubmitStatus.REJECTED)
        if not response.is_success:
            return unresolved
        try:
            data = response.json()
        except ValueError:
            return unresolved
        if not isinstance(data, dict):
            return unresolved
        raw_status = data.get("status")
        if raw_status not in [item.value for item in SubmitStatus]:
            return unresolved
        # Core echoes the sent command's identity, replays and conflicts included.
        outcome_id = _core_outcome_id(data.get("outcome_id"))
        if not (
            ident(data.get("command_id"))
            and data.get("command_id") == cmd_payload.get("command_id")
            and ident(data.get("world_id"))
            and data.get("world_id") == cmd_payload.get("world_id")
            and outcome_id is not None
        ):
            return unresolved
        return SubmitOutcome(SubmitStatus(raw_status), outcome_id)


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
        if _explicit_not_found(
            data, world_id=request.world_id, command_id=request.command_id
        ):
            return CoreEffectFact(status="NOT_FOUND")
        # Anything else is an effect only if Core says this command was accepted.
        # "MALFORMED" is not a CoreEffectFact shape, so the caller refuses to send.
        if (
            data.get("status") != "ACCEPTED"
            or data.get("command_id") != request.command_id
            or data.get("world_id") != request.world_id
        ):
            return CoreEffectFact(status="MALFORMED")
        # Values are passed through unconverted; ``well_formed`` rejects a missing
        # or mistyped one. Only the names Core's command record uses are mapped.
        return CoreEffectFact(
            status="FOUND",
            event_id=data.get("event_id"),
            event_type=data.get("event_type"),
            schema_version=data.get("schema_version"),
            world_id=data.get("world_id"),
            causation_id=data.get("causation_id", data.get("command_id")),
            aggregate_type=data.get("aggregate_type", data.get("target_type")),
            aggregate_id=data.get("aggregate_id", data.get("target_id")),
            lot_id=data.get("lot_id", data.get("target_id")),
            material_hold_id=data.get("material_hold_id"),
            reason=data.get("reason"),
            command_id=data.get("command_id"),
            idempotency_key=data.get("idempotency_key"),
            command_digest=data.get("command_digest"),
            command_type=data.get("command_type"),
        )

    def lookup(
        self, binding: ActionBinding, command_id: str, idempotency_key: str
    ) -> ReconciliationFact | None:
        data = self._fetch_effect_raw(world_id=binding.world_id, command_id=command_id)
        if data is None:
            return None
        if _explicit_not_found(data, world_id=binding.world_id, command_id=command_id):
            return ReconciliationFact(
                world_id=binding.world_id,
                command_id=command_id,
                idempotency_key=idempotency_key,
                command_digest=binding.command_digest,
                status="UNKNOWN",
                outcome_id=None,
            )
        status = data.get("status")
        if status not in [item.value for item in SubmitStatus]:
            return None
        if status == SubmitStatus.UNRESOLVED.value:
            status = "UNKNOWN"
        # Identity comes from Core's record only, never from the request.
        world, command, key, command_digest = (
            data.get(name)
            for name in ("world_id", "command_id", "idempotency_key", "command_digest")
        )
        if not (
            isinstance(world, str)
            and isinstance(command, str)
            and isinstance(key, str)
            and isinstance(command_digest, str)
        ):
            return None
        outcome_id = _core_outcome_id(data.get("outcome_id"))
        if status != "UNKNOWN" and outcome_id is None:
            return None
        return ReconciliationFact(
            world_id=world,
            command_id=command,
            idempotency_key=key,
            command_digest=command_digest,
            status=status,
            outcome_id=outcome_id,
        )
