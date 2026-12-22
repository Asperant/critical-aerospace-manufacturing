"""Authenticated Twin transport for the exact Core scheduling-facts read grant."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from .scheduling_snapshot_provider import SchedulingSnapshotProviderError

CORE_SCHEDULING_FACTS_SCOPE = "core:scheduling-facts:read"
CORE_SCHEDULING_FACTS_ROUTE = "/internal/v1/worlds"


class CoreSchedulingFactsCredentials(Protocol):
    """Credential port for one explicitly provisioned client/scope binding."""

    def access_token(self, *, audience: str, scope: str) -> str: ...


class CoreSchedulingFactsHttpSource:
    """Read a bounded Core scheduling-facts cut over authenticated HTTP."""

    def __init__(
        self,
        *,
        client: httpx.Client,
        credentials: CoreSchedulingFactsCredentials,
        core_audience: str,
        allow_private_internal_http: bool = False,
    ) -> None:
        endpoint = client.base_url
        if not isinstance(core_audience, str) or not core_audience.strip():
            raise SchedulingSnapshotProviderError("CORE_AUDIENCE_REQUIRED")
        if not endpoint.host or not (
            endpoint.scheme == "https"
            or (
                allow_private_internal_http
                and endpoint.scheme == "http"
                and endpoint.host == "demo-core"
            )
        ):
            raise SchedulingSnapshotProviderError("CORE_ENDPOINT_TRANSPORT_REJECTED")
        self._client = client
        self._credentials = credentials
        self._core_audience = core_audience

    def read_current(
        self,
        *,
        world_id: str,
        branch_id: str,
        simulation_run_id: str,
        lot_visit_ids: Mapping[str, str],
        equipment_ids: tuple[str, ...],
    ) -> Mapping[str, Any]:
        if any(
            not isinstance(value, str) or not value.strip()
            for value in (world_id, branch_id, simulation_run_id)
        ):
            raise SchedulingSnapshotProviderError("CORE_QUERY_SCOPE_REQUIRED")
        if not lot_visit_ids or not equipment_ids:
            raise SchedulingSnapshotProviderError("CORE_QUERY_ENTITY_SCOPE_REQUIRED")
        if any(
            not isinstance(lot_id, str)
            or not lot_id.strip()
            or not isinstance(visit_id, str)
            or not visit_id.strip()
            for lot_id, visit_id in lot_visit_ids.items()
        ):
            raise SchedulingSnapshotProviderError("CORE_QUERY_ROUTE_BINDING_INVALID")
        if any(
            not isinstance(identity, str) or not identity.strip()
            for identity in equipment_ids
        ):
            raise SchedulingSnapshotProviderError(
                "CORE_QUERY_EQUIPMENT_BINDING_INVALID"
            )
        token = self._credentials.access_token(
            audience=self._core_audience,
            scope=CORE_SCHEDULING_FACTS_SCOPE,
        )
        if not isinstance(token, str) or not token.strip():
            raise SchedulingSnapshotProviderError("CORE_SERVICE_CREDENTIAL_UNAVAILABLE")
        url = (
            f"{CORE_SCHEDULING_FACTS_ROUTE}/{quote(world_id, safe='')}"
            "/scheduling-facts"
        )
        try:
            response = self._client.post(
                url,
                json={
                    "contract_version": "core.scheduling-facts.v1",
                    "world_id": world_id,
                    "branch_id": branch_id,
                    "simulation_run_id": simulation_run_id,
                    "lot_visit_ids": dict(sorted(lot_visit_ids.items())),
                    "equipment_ids": sorted(equipment_ids),
                },
                headers={"Authorization": f"Bearer {token}"},
                follow_redirects=False,
            )
        except httpx.HTTPError as exc:
            raise SchedulingSnapshotProviderError(
                "CORE_QUERY_TRANSPORT_FAILED"
            ) from exc
        if response.status_code != 200:
            raise SchedulingSnapshotProviderError("CORE_QUERY_NOT_ACCEPTED")
        try:
            result = response.json()
        except ValueError as exc:
            raise SchedulingSnapshotProviderError(
                "CORE_QUERY_RESPONSE_INVALID"
            ) from exc
        if not isinstance(result, Mapping):
            raise SchedulingSnapshotProviderError("CORE_QUERY_RESPONSE_INVALID")
        return result
