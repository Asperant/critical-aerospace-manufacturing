"""WP-OBJ-002: age-based expiry of ephemeral (RC-D) artifacts (NFR-RES-006).

Only recovery class RC-D expires; RC-B (critical) and RC-C (rebuildable) never
do, and asking for them is refused. An RC-D version whose registry row has not
changed for ``older_than`` walks the 02 lifecycle through the registry, one
compare-and-set transition at a time:

    RESERVED/UPLOADING -> ABORTED, VALIDATING -> FAILED,
    -> DELETE_ELIGIBLE -> PENDING_DELETE -> (object deleted) -> DELETED

The bytes are deleted only while the version is PENDING_DELETE, and the tombstone
DELETED is written only after the delete succeeded, so a crash leaves either a
readable version or a PENDING_DELETE row that the next run resumes regardless of
its age. A version another writer moved concurrently is skipped, never forced.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Protocol, cast

from cap_artifacts.errors import StoreError
from cap_artifacts.reference import ArtifactReference

EXPIRING_CLASS = "RC-D"
DEFAULT_DAYS = 7

# The next step towards DELETE_ELIGIBLE from each status (02 lifecycle table).
TOWARDS_DELETE = {
    "RESERVED": "ABORTED",
    "UPLOADING": "ABORTED",
    "VALIDATING": "FAILED",
    "AVAILABLE": "DELETE_ELIGIBLE",
    "QUARANTINED": "DELETE_ELIGIBLE",
    "FAILED": "DELETE_ELIGIBLE",
    "ABORTED": "DELETE_ELIGIBLE",
    "RETIRED": "DELETE_ELIGIBLE",
    "DELETE_ELIGIBLE": "PENDING_DELETE",
}


class ExpiryRegistry(Protocol):
    def expiry_candidates(
        self, retention_class: str, cutoff: dt.datetime
    ) -> Iterator[ArtifactReference]: ...

    def transition(self, ref: ArtifactReference, status: str) -> ArtifactReference: ...


@dataclass
class ExpiryReport:
    deleted: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.failed


def _object(ref: ArtifactReference) -> tuple[str, str]:
    storage = cast(dict[str, str], ref.data["storage"])
    return storage["bucket"], storage["key"]


def _label(ref: ArtifactReference) -> str:
    bucket, key = _object(ref)
    return f"{ref.artifact_id} v{ref.data['version']} ({bucket}/{key})"


def expire(
    registry: ExpiryRegistry,
    delete_object: Callable[[str, str], None],
    *,
    retention_class: str = EXPIRING_CLASS,
    older_than: dt.timedelta = dt.timedelta(days=DEFAULT_DAYS),
    now: dt.datetime | None = None,
    dry_run: bool = False,
) -> ExpiryReport:
    if retention_class != EXPIRING_CLASS:
        raise ValueError(
            f"only {EXPIRING_CLASS} artifacts expire; {retention_class} is retained"
        )
    if older_than <= dt.timedelta(0):
        raise ValueError("older_than must be positive")
    cutoff = (now or dt.datetime.now(dt.UTC)) - older_than
    report = ExpiryReport()
    for ref in registry.expiry_candidates(retention_class, cutoff):
        label = _label(ref)
        if dry_run:
            report.planned.append(f"{label} {ref.lifecycle_status}")
            continue
        try:
            while ref.lifecycle_status != "PENDING_DELETE":
                ref = registry.transition(ref, TOWARDS_DELETE[ref.lifecycle_status])
        except (StoreError, ValueError) as exc:  # concurrent move or refused transition
            report.skipped.append(f"{label}: {exc}")
            continue
        try:
            delete_object(*_object(ref))
        except StoreError as exc:
            report.failed.append(
                f"{label}: object delete failed, left PENDING_DELETE: {exc}"
            )
            continue
        try:
            registry.transition(ref, "DELETED")
        except StoreError as exc:
            report.failed.append(
                f"{label}: bytes deleted but tombstone not written: {exc}"
            )
            continue
        report.deleted.append(label)
    return report
