"""BFF InspectionReader backed by Vision outbox, Core authority, and SeaweedFS."""

from __future__ import annotations

import os
from typing import Any

import psycopg
from cap_artifacts import (
    ArtifactReference,
    ArtifactStore,
    S3Client,
    StoreConfig,
    StoreError,
)
from operations_bff.actor import ActorContext
from operations_bff.errors import Unavailable
from operations_bff.inspection import InspectionGrant
from psycopg.rows import DictRow, dict_row


class DemoVisionInspectionReader:
    """Read-only Vision observation + SeaweedFS artifact reader for Operations BFF."""

    def __init__(
        self,
        *,
        pg_dsn: str,
        artifact_store: ArtifactStore | None,
    ) -> None:
        self._pg_dsn = pg_dsn
        self._store = artifact_store

    @classmethod
    def from_env(cls, pg_dsn: str) -> DemoVisionInspectionReader:
        store: ArtifactStore | None = None
        if os.environ.get("CAP_S3_ENDPOINT", "").strip():
            try:
                config = StoreConfig.from_env(role="reader")
                store = ArtifactStore(S3Client(config))
            except StoreError:
                store = None
        return cls(pg_dsn=pg_dsn, artifact_store=store)

    def lookup(
        self, actor: ActorContext, observation_id: str
    ) -> InspectionGrant | None:
        with psycopg.Connection[DictRow].connect(
            self._pg_dsn, row_factory=dict_row
        ) as conn:
            row = conn.execute(
                "SELECT payload FROM vision.inspection_observation_outbox "
                "WHERE payload->>'observation_id' = %s "
                "AND payload->'context'->>'world_id' = %s "
                "ORDER BY created_at DESC LIMIT 1",
                (observation_id, actor.world_id),
            ).fetchone()
            if row is None:
                return None
            obs: dict[str, Any] = dict(row["payload"])
            subj_raw = obs.get("subject")
            subj = subj_raw if isinstance(subj_raw, dict) else {}
            lot_id = subj.get("lot_id")
            if not isinstance(lot_id, str) or not lot_id.strip():
                return None
            core_lot = conn.execute(
                "SELECT id FROM core.lot WHERE id = %s", (lot_id,)
            ).fetchone()
            accepted = core_lot is not None
        shadow = bool(obs.get("shadow", False))
        return InspectionGrant(
            actor=actor,
            observation=obs,
            accepted=accepted,
            shadow=shadow,
        )

    def read_available(
        self, grant: InspectionGrant, reference: dict[str, Any]
    ) -> bytes:
        if self._store is None:
            raise Unavailable(
                "ArtifactStore is not configured for BFF inspection reads"
            )
        try:
            ref = ArtifactReference.from_dict(reference)
            return self._store.read(ref)
        except (StoreError, ValueError) as exc:
            raise Unavailable("Inspection artifact could not be verified") from exc
