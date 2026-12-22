"""Authenticated Twin transport for the exact Core event-history read grant."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol, TypeGuard
from urllib.parse import quote

import httpx

CORE_EVENT_HISTORY_SCOPE = "core:event-history:read"
CORE_EVENT_HISTORY_ROUTE = "/internal/v1/worlds"
MAX_PAGE_SIZE = 250


class EventHistorySourceError(RuntimeError):
    """Core history is denied, malformed or unavailable."""


class CoreEventHistoryCredentials(Protocol):
    def access_token(self, *, audience: str, scope: str) -> str: ...


def _key(value: object) -> TypeGuard[Mapping[str, Any]]:
    return (
        isinstance(value, Mapping)
        and isinstance(value.get("created_at"), str)
        and bool(value["created_at"].strip())
        and isinstance(value.get("outbox_id"), str)
        and bool(value["outbox_id"].strip())
    )


def _key_tuple(value: Mapping[str, Any]) -> tuple[datetime, str]:
    timestamp = value["created_at"].replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(timestamp)
    except ValueError as exc:
        raise EventHistorySourceError("CORE_EVENT_HISTORY_ORDER_KEY_INVALID") from exc
    if parsed.utcoffset() is None:
        raise EventHistorySourceError("CORE_EVENT_HISTORY_ORDER_KEY_INVALID")
    return parsed.astimezone(UTC), value["outbox_id"]


class CoreEventHistoryHttpSource:
    """Fetch bounded, scope-bound pages without replacing source event envelopes."""

    def __init__(
        self,
        *,
        client: httpx.Client,
        credentials: CoreEventHistoryCredentials,
        core_audience: str,
        allow_private_internal_http: bool = False,
    ) -> None:
        endpoint = client.base_url
        if not isinstance(core_audience, str) or not core_audience.strip():
            raise EventHistorySourceError("CORE_AUDIENCE_REQUIRED")
        if not endpoint.host or not (
            endpoint.scheme == "https"
            or (
                allow_private_internal_http
                and endpoint.scheme == "http"
                and endpoint.host == "demo-core"
            )
        ):
            raise EventHistorySourceError("CORE_ENDPOINT_TRANSPORT_REJECTED")
        self._client = client
        self._credentials = credentials
        self._core_audience = core_audience

    def read_page(
        self,
        *,
        world_id: str,
        simulation_run_id: str,
        branch_id: str,
        limit: int = 100,
        after_event_id: str | None = None,
        cursor: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        if any(
            not isinstance(value, str) or not value.strip()
            for value in (world_id, simulation_run_id, branch_id)
        ):
            raise EventHistorySourceError("CORE_QUERY_SCOPE_REQUIRED")
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise EventHistorySourceError("CORE_QUERY_LIMIT_INVALID")
        request_body: dict[str, object] = {
            "contract_version": "core.event-history.v1",
            "world_id": world_id,
            "simulation_run_id": simulation_run_id,
            "branch_id": branch_id,
            "limit": limit,
        }
        if after_event_id is not None:
            if not isinstance(after_event_id, str) or not after_event_id.strip():
                raise EventHistorySourceError("CORE_REPLAY_START_INVALID")
            if cursor is not None:
                raise EventHistorySourceError("CORE_REPLAY_START_WITH_CURSOR")
            request_body["after_event_id"] = after_event_id
        if cursor is not None:
            if any(
                cursor.get(name) != expected
                for name, expected in (
                    ("world_id", world_id),
                    ("simulation_run_id", simulation_run_id),
                    ("branch_id", branch_id),
                )
            ):
                raise EventHistorySourceError("CORE_CURSOR_SCOPE_MISMATCH")
            if not _key(cursor.get("after")) or not _key(cursor.get("replay_boundary")):
                raise EventHistorySourceError("CORE_CURSOR_INVALID")
            request_body["cursor"] = dict(cursor)

        token = self._credentials.access_token(
            audience=self._core_audience, scope=CORE_EVENT_HISTORY_SCOPE
        )
        if not isinstance(token, str) or not token.strip():
            raise EventHistorySourceError("CORE_SERVICE_TOKEN_REQUIRED")
        try:
            response = self._client.post(
                f"{CORE_EVENT_HISTORY_ROUTE}/{quote(world_id, safe='')}/event-history/query",
                json=request_body,
                headers={"Authorization": f"Bearer {token}"},
            )
            response.raise_for_status()
            result = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise EventHistorySourceError("CORE_EVENT_HISTORY_UNAVAILABLE") from exc
        if not isinstance(result, Mapping):
            raise EventHistorySourceError("CORE_EVENT_HISTORY_RESPONSE_INVALID")
        if (
            result.get("contract_version") != "core.event-history.v1"
            or result.get("world_id") != world_id
            or result.get("simulation_run_id") != simulation_run_id
            or result.get("branch_id") != branch_id
            or not isinstance(result.get("records"), list)
            or len(result["records"]) > limit
            or type(result.get("has_more")) is not bool
        ):
            raise EventHistorySourceError("CORE_EVENT_HISTORY_SCOPE_OR_SHAPE_INVALID")
        for record in result["records"]:
            if not isinstance(record, Mapping) or not isinstance(
                record.get("event"), Mapping
            ):
                raise EventHistorySourceError("CORE_EVENT_HISTORY_RECORD_INVALID")
            event = record["event"]
            if event.get("world_id") != world_id:
                raise EventHistorySourceError("CORE_EVENT_HISTORY_WORLD_MISMATCH")
            payload = event.get("payload")
            payload = payload if isinstance(payload, Mapping) else {}
            event_run = (
                event.get("simulation_run_id")
                or payload.get("simulation_run_id")
                or payload.get("run_id")
            )
            event_branch = event.get("branch_id") or payload.get("branch_id")
            if event_run is not None and event_run != simulation_run_id:
                raise EventHistorySourceError("CORE_EVENT_HISTORY_RUN_MISMATCH")
            if event_branch is not None and event_branch != branch_id:
                raise EventHistorySourceError("CORE_EVENT_HISTORY_BRANCH_MISMATCH")

        boundary = result.get("replay_boundary")
        if boundary is not None and not _key(boundary):
            raise EventHistorySourceError("CORE_REPLAY_BOUNDARY_INVALID")
        if result["records"] and boundary is None:
            raise EventHistorySourceError("CORE_REPLAY_BOUNDARY_REQUIRED")
        previous = None
        for record in result["records"]:
            if not _key(boundary):
                raise EventHistorySourceError("CORE_REPLAY_BOUNDARY_REQUIRED")
            position = _key_tuple(record)
            if previous is not None and position <= previous:
                raise EventHistorySourceError("CORE_EVENT_HISTORY_ORDER_INVALID")
            if position > _key_tuple(boundary):
                raise EventHistorySourceError("CORE_EVENT_HISTORY_BOUNDARY_OVERRUN")
            previous = position
        if (
            cursor is not None
            and result["records"]
            and (previous is None or previous <= _key_tuple(cursor["after"]))
        ):
            raise EventHistorySourceError("CORE_EVENT_HISTORY_CURSOR_STALE")
        if result["has_more"]:
            next_cursor = result.get("next_cursor")
            if not isinstance(next_cursor, Mapping) or any(
                next_cursor.get(name) != expected
                for name, expected in (
                    ("world_id", world_id),
                    ("simulation_run_id", simulation_run_id),
                    ("branch_id", branch_id),
                )
            ):
                raise EventHistorySourceError("CORE_NEXT_CURSOR_SCOPE_INVALID")
            if (
                not _key(next_cursor.get("after"))
                or next_cursor.get("replay_boundary") != boundary
            ):
                raise EventHistorySourceError("CORE_NEXT_CURSOR_BOUNDARY_INVALID")
            if not result["records"] or _key_tuple(next_cursor["after"]) != _key_tuple(
                result["records"][-1]
            ):
                raise EventHistorySourceError("CORE_NEXT_CURSOR_POSITION_INVALID")
        elif "next_cursor" in result:
            raise EventHistorySourceError("CORE_UNEXPECTED_NEXT_CURSOR")
        return result

    def pages(
        self,
        *,
        world_id: str,
        simulation_run_id: str,
        branch_id: str,
        limit: int = 100,
        after_event_id: str | None = None,
    ) -> Iterator[Mapping[str, Any]]:
        """Iterate one fixed-boundary replay from its first page to completion."""
        cursor = None
        while True:
            page = self.read_page(
                world_id=world_id,
                simulation_run_id=simulation_run_id,
                branch_id=branch_id,
                limit=limit,
                after_event_id=after_event_id,
                cursor=cursor,
            )
            yield page
            if not page["has_more"]:
                return
            cursor = page["next_cursor"]
            after_event_id = None
