"""Read-only inspection projection. The upstream verifies Core acceptance and grants."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Protocol

from .actor import ActorContext
from .errors import Forbidden, Unavailable


@dataclass(frozen=True)
class InspectionGrant:
    actor: ActorContext
    observation: dict[str, Any]
    accepted: bool
    shadow: bool


class InspectionReader(Protocol):
    """Return a schema-validated observation only after per-actor scope checks."""

    def lookup(
        self, actor: ActorContext, observation_id: str
    ) -> InspectionGrant | None: ...
    def read_available(
        self, grant: InspectionGrant, reference: dict[str, Any]
    ) -> bytes:
        """Redeem short-lived scoped access to one AVAILABLE version."""
        ...


def lookup(
    reader: InspectionReader, actor: ActorContext, observation_id: str
) -> InspectionGrant:
    grant = reader.lookup(actor, observation_id)
    if (
        grant is None
        or grant.actor != actor
        or grant.accepted is not True
        or grant.shadow is not False
        or grant.observation.get("observation_id") != observation_id
        or grant.observation["context"]["world_id"] != actor.world_id
        or grant.observation.get("event_type") != "vision.inspection-observation"
        or grant.observation.get("schema_version") != 1
    ):
        raise Forbidden("Inspection unavailable in this scope")
    return grant


def image(
    reader: InspectionReader, grant: InspectionGrant, defect_id: str | None
) -> bytes:
    obs = grant.observation
    ref = (
        obs["source_artifact"]
        if defect_id is None
        else next(
            (d["mask_artifact"] for d in obs["defects"] if d["defect_id"] == defect_id),
            None,
        )
    )
    expected = "inspection_image" if defect_id is None else "inspection_mask"
    if (
        not ref
        or ref["artifact_type"] != expected
        or ref["checksum"]["algorithm"] != "sha256"
    ):
        raise Forbidden("No matching inspection artifact")
    data = reader.read_available(grant, ref)
    if (
        not data.startswith(b"\x89PNG\r\n\x1a\n")
        or len(data) > 32 * 1024**2
        or sha256(data).hexdigest() != ref["checksum"]["value"]
    ):
        raise Unavailable("Inspection artifact could not be verified")
    return data
