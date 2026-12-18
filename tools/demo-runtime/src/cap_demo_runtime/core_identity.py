"""Authenticated Simulator transport for the Core-owned identity snapshot."""

from __future__ import annotations

from typing import Protocol
from urllib.parse import urlsplit

import httpx
from manufacturing_core.identity_snapshot_v1 import (
    SimulatorIdentitySnapshotRequestV1,
    SimulatorIdentitySnapshotV1,
)

CORE_IDENTITY_SNAPSHOT_PATH = "/v1/simulator/identity-snapshot"
CORE_IDENTITY_SNAPSHOT_SCOPE = "core:simulator-identity:read"


class AccessTokenSource(Protocol):
    def token(self) -> str: ...


class CoreIdentitySnapshotError(RuntimeError):
    """Non-secret query failure with a stable code."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class CoreIdentitySnapshotHttpSource:
    """Fetch the exact read-only Core identity closure over the service network.

    The token source must be the CHG-094 cap-simulator-history client-credentials
    provider. This adapter never accepts identity, scope, or permission headers
    from scenario data. It checks the exact request context against Core's
    response before exposing the snapshot to the history binder.
    """

    def __init__(
        self,
        *,
        core_url: str,
        tokens: AccessTokenSource,
        client: httpx.Client | None = None,
    ) -> None:
        parsed = urlsplit(core_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Core service URL must be an absolute HTTP(S) origin")
        self._url = core_url.rstrip("/") + CORE_IDENTITY_SNAPSHOT_PATH
        self._tokens = tokens
        self._client = client or httpx.Client(timeout=5.0)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def query(
        self, request: SimulatorIdentitySnapshotRequestV1
    ) -> SimulatorIdentitySnapshotV1:
        if not isinstance(request, SimulatorIdentitySnapshotRequestV1):
            raise TypeError("SimulatorIdentitySnapshotRequestV1 is required")
        try:
            token = self._tokens.token()
            if not token or any(char.isspace() for char in token):
                raise CoreIdentitySnapshotError("CORE_TOKEN_UNAVAILABLE")
            response = self._client.post(
                self._url,
                headers={"Authorization": f"Bearer {token}"},
                json=request.model_dump(mode="json"),
            )
        except CoreIdentitySnapshotError:
            raise
        except Exception as exc:
            raise CoreIdentitySnapshotError("CORE_IDENTITY_QUERY_UNAVAILABLE") from exc
        if response.status_code != 200:
            raise CoreIdentitySnapshotError(
                f"CORE_IDENTITY_QUERY_HTTP_{response.status_code}"
            )
        try:
            snapshot = SimulatorIdentitySnapshotV1.model_validate(response.json())
        except Exception as exc:
            raise CoreIdentitySnapshotError("CORE_IDENTITY_RESPONSE_INVALID") from exc
        if (
            snapshot.world_id != request.world_id
            or snapshot.simulation_run_id != request.simulation_run_id
            or snapshot.branch_id != request.branch_id
        ):
            raise CoreIdentitySnapshotError("CORE_IDENTITY_CONTEXT_MISMATCH")
        return snapshot
