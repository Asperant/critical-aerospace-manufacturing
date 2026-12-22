"""Read-only incident timeline projection over authenticated Automation history."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse

from .actor import authenticate_request
from .errors import PermissionDenied, Unavailable
from .observability import CORRELATION_HEADER
from .session import SessionManager

AUTOMATION_HISTORY_CONTRACT = "automation.workflow-history.v1"
AUTOMATION_HISTORY_AUDIENCE = "automation-service"
AUTOMATION_HISTORY_SCOPE = "automation:workflow-history:read"
AUTOMATION_HISTORY_PROJECTION = "READ_ONLY_AUDIT_PROJECTION"
MAX_LIMIT = 200


class ScopedTokenProvider(Protocol):
    def access_token(self, *, audience: str, scope: str) -> str: ...


@dataclass(frozen=True)
class IncidentTimelineQuery:
    world_id: str
    correlation_id: str
    request_correlation_id: str


class AutomationHistoryReader(Protocol):
    def read(self, query: IncidentTimelineQuery) -> Mapping[str, Any]: ...


class AutomationHistoryHTTPClient:
    """Calls only the authenticated, bounded Automation history query."""

    def __init__(
        self,
        *,
        base_url: str,
        credentials: ScopedTokenProvider,
        http_client: httpx.Client,
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("Automation history URL must be absolute HTTP(S)")
        self._base_url = base_url.rstrip("/")
        self._credentials = credentials
        self._http = http_client

    def read(self, query: IncidentTimelineQuery) -> Mapping[str, Any]:
        if not all(
            item.strip()
            for item in (
                query.world_id,
                query.correlation_id,
                query.request_correlation_id,
            )
        ):
            raise Unavailable("Incident timeline query context is unavailable")
        try:
            token = self._credentials.access_token(
                audience=AUTOMATION_HISTORY_AUDIENCE,
                scope=AUTOMATION_HISTORY_SCOPE,
            )
            if not isinstance(token, str) or not token.strip():
                raise ValueError("Automation history token is empty")
            response = self._http.get(
                f"{self._base_url}/internal/v1/workflows/history",
                params={
                    "world_id": query.world_id,
                    "correlation_id": query.correlation_id,
                    "limit": MAX_LIMIT,
                },
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                    "Cache-Control": "no-store",
                    CORRELATION_HEADER: query.request_correlation_id,
                },
            )
        except Exception as error:
            raise Unavailable("Automation history is unavailable") from error
        if response.status_code in {401, 403}:
            raise PermissionDenied("Automation history read was denied")
        if response.status_code != 200:
            raise Unavailable("Automation history is unavailable")
        try:
            body = response.json()
        except ValueError as error:
            raise Unavailable("Automation history response is invalid") from error
        if not isinstance(body, dict):
            raise Unavailable("Automation history response is invalid")
        return body


class IncidentTimelineService:
    def __init__(self, reader: AutomationHistoryReader) -> None:
        self._reader = reader

    def get(
        self,
        query: IncidentTimelineQuery,
        *,
        generated_at: datetime,
    ) -> dict[str, object]:
        if generated_at.tzinfo is None or generated_at.utcoffset() != UTC.utcoffset(
            generated_at
        ):
            raise Unavailable("Incident timeline clock is invalid")
        body = self._reader.read(query)
        if (
            body.get("contract_version") != AUTOMATION_HISTORY_CONTRACT
            or body.get("projection_authority") != AUTOMATION_HISTORY_PROJECTION
            or body.get("world_id") != query.world_id
            or not isinstance(body.get("items"), list)
        ):
            raise Unavailable("Automation history response is invalid")
        items = body["items"]
        assert isinstance(items, list)
        records: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        for record in items:
            if (
                not isinstance(record, dict)
                or record.get("contract_version") != AUTOMATION_HISTORY_CONTRACT
                or record.get("projection_authority") != AUTOMATION_HISTORY_PROJECTION
                or record.get("world_id") != query.world_id
                or record.get("correlation_id") != query.correlation_id
                or not _nonblank(record.get("workflow_id"))
                or not _nonblank(record.get("run_id"))
                or not _nonblank(record.get("action_id"))
                or not _nonblank(record.get("proposal_id"))
                or not _nonblank(record.get("proposal_revision"))
                or not _nonblank(record.get("plan_id"))
                or not _sha256_digest(record.get("content_digest"))
                or not _sha256_digest(record.get("command_digest"))
                or not _approval_link_valid(record.get("approval_link"))
                or (
                    record.get("outcome") is not None
                    and not isinstance(record.get("outcome"), dict)
                )
                or not isinstance(record.get("timeline"), list)
                or not record.get("timeline")
            ):
                raise Unavailable("Automation history binding is invalid")
            content = {
                key: value for key, value in record.items() if key != "content_digest"
            }
            try:
                expected_digest = (
                    "sha256:"
                    + hashlib.sha256(
                        json.dumps(
                            content,
                            sort_keys=True,
                            separators=(",", ":"),
                            allow_nan=False,
                        ).encode("utf-8")
                    ).hexdigest()
                )
            except (TypeError, ValueError) as error:
                raise Unavailable("Automation history content is invalid") from error
            if record.get("content_digest") != expected_digest:
                raise Unavailable("Automation history digest is invalid")
            records.append(record)
            seen_sequences: set[int] = set()
            for entry in record["timeline"]:
                if (
                    not isinstance(entry, dict)
                    or type(entry.get("sequence")) is not int
                    or entry["sequence"] < 1
                    or not _nonblank(entry.get("state"))
                    or not _nonblank(entry.get("actor_kind"))
                    or not _nonblank(entry.get("summary"))
                    or (
                        entry.get("wait_reason") is not None
                        and not _nonblank(entry.get("wait_reason"))
                    )
                    or (
                        entry.get("evidence_ref") is not None
                        and not _nonblank(entry.get("evidence_ref"))
                    )
                ):
                    raise Unavailable("Automation timeline entry is invalid")
                if entry["sequence"] in seen_sequences:
                    raise Unavailable("Automation timeline sequence is duplicated")
                seen_sequences.add(entry["sequence"])
                occurred_at = entry.get("recorded_at")
                if not _nonblank(occurred_at):
                    raise Unavailable("Automation timeline timestamp is invalid")
                try:
                    instant = datetime.fromisoformat(
                        str(occurred_at).replace("Z", "+00:00")
                    )
                except ValueError as error:
                    raise Unavailable(
                        "Automation timeline timestamp is invalid"
                    ) from error
                if instant.tzinfo is None:
                    raise Unavailable("Automation timeline timestamp is invalid")
                events.append(
                    {
                        "occurred_at": instant.astimezone(UTC)
                        .isoformat()
                        .replace("+00:00", "Z"),
                        "source": "automation-service",
                        "workflow_id": record.get("workflow_id"),
                        "run_id": record.get("run_id"),
                        "action_id": record.get("action_id"),
                        "sequence": entry.get("sequence"),
                        "state": entry.get("state"),
                        "wait_reason": entry.get("wait_reason"),
                        "actor_kind": entry.get("actor_kind"),
                        "summary": entry.get("summary"),
                        "evidence_ref": entry.get("evidence_ref"),
                    }
                )
            if seen_sequences != set(range(1, len(seen_sequences) + 1)):
                raise Unavailable("Automation timeline sequence has a gap")
        events.sort(
            key=lambda event: (
                str(event["occurred_at"]),
                str(event["workflow_id"]),
                int(event["sequence"]),
            )
        )
        digest_refs = [
            {
                "workflow_id": record.get("workflow_id"),
                "run_id": record.get("run_id"),
                "action_id": record.get("action_id"),
                "content_digest": record.get("content_digest"),
                "proposal_id": record.get("proposal_id"),
                "proposal_revision": record.get("proposal_revision"),
                "plan_id": record.get("plan_id"),
                "approval_request_id": (record.get("approval_link") or {}).get(
                    "approval_request_id"
                )
                if isinstance(record.get("approval_link"), dict)
                else None,
                "command_digest": record.get("command_digest"),
                "outcome": record.get("outcome"),
            }
            for record in records
        ]
        return {
            "contract_version": "bff.incident-timeline.v1",
            "projection_authority": "READ_ONLY_COMPOSITION",
            "meta": {
                "generated_at": generated_at.astimezone(UTC)
                .isoformat()
                .replace("+00:00", "Z"),
                "world_id": query.world_id,
                "correlation_id": query.correlation_id,
                "request_correlation_id": query.request_correlation_id,
                "sources": [AUTOMATION_HISTORY_CONTRACT],
            },
            "events": events,
            "records": digest_refs,
        }


def _nonblank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _sha256_digest(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None
    )


def _approval_link_valid(value: object) -> bool:
    if value is None:
        return True
    return (
        isinstance(value, dict)
        and _nonblank(value.get("approval_request_id"))
        and _sha256_digest(value.get("binding_digest"))
    )


def mount_incident_timeline_route(
    app: FastAPI,
    *,
    sessions: SessionManager,
    service: IncidentTimelineService | None,
    clock: Callable[[], datetime],
) -> None:
    @app.get("/v1/incidents/timeline", operation_id="getIncidentTimeline")
    def get_incident_timeline(
        request: Request,
        world_id: str = Query(min_length=1, max_length=128, pattern=r"\S"),
        correlation_id: str = Query(min_length=1, max_length=256, pattern=r"\S"),
    ) -> JSONResponse:
        authenticate_request(
            sessions,
            method="GET",
            cookies=request.cookies,
            headers=request.headers,
            now=clock(),
        )
        request_correlation_id = getattr(request.state, "correlation_id", None)
        if not isinstance(request_correlation_id, str) or not request_correlation_id:
            raise Unavailable("BFF correlation context is unavailable")
        if service is None:
            raise Unavailable("Automation history integration is unavailable")
        result = service.get(
            IncidentTimelineQuery(
                world_id=world_id,
                correlation_id=correlation_id,
                request_correlation_id=request_correlation_id,
            ),
            generated_at=clock(),
        )
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
