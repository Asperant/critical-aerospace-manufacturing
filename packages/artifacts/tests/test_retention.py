"""RC-D expiry walk over a fake registry (WP-OBJ-002, NFR-RES-006)."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from typing import Any

import pytest
from cap_artifacts.errors import StoreError
from cap_artifacts.reference import ArtifactReference
from cap_artifacts.retention import TOWARDS_DELETE, expire

NOW = dt.datetime(2026, 12, 13, tzinfo=dt.UTC)


class FakeRef:
    def __init__(self, status: str, n: int = 1) -> None:
        self.data: dict[str, Any] = {
            "artifact_id": f"00000000-0000-0000-0000-00000000000{n}",
            "version": 1,
            "lifecycle_status": status,
            "storage": {"bucket": "cap-artifacts-rc-d", "key": f"v1/x/{n:02d}/obj"},
        }

    @property
    def artifact_id(self) -> str:
        return str(self.data["artifact_id"])

    @property
    def lifecycle_status(self) -> str:
        return str(self.data["lifecycle_status"])


class FakeRegistry:
    def __init__(self, refs: list[FakeRef], refuse: str | None = None) -> None:
        self.refs = refs
        self.refuse = refuse
        self.moves: list[tuple[str, str]] = []
        self.cutoffs: list[dt.datetime] = []

    def expiry_candidates(
        self, retention_class: str, cutoff: dt.datetime
    ) -> Iterator[ArtifactReference]:
        self.cutoffs.append(cutoff)
        yield from self.refs  # type: ignore[misc]

    def transition(self, ref: Any, status: str) -> Any:
        if status == self.refuse:
            raise StoreError(f"no longer {ref.lifecycle_status}")
        self.moves.append((ref.lifecycle_status, status))
        moved = FakeRef(status)
        moved.data = {**ref.data, "lifecycle_status": status}
        return moved


@pytest.mark.parametrize("status", sorted(TOWARDS_DELETE) + ["PENDING_DELETE"])
def test_every_status_reaches_a_tombstone_after_the_bytes_are_gone(status: str) -> None:
    registry = FakeRegistry([FakeRef(status)])
    deleted: list[tuple[str, str]] = []
    report = expire(registry, lambda b, k: deleted.append((b, k)), now=NOW)  # type: ignore[arg-type]
    assert report.deleted and report.clean
    assert deleted == [("cap-artifacts-rc-d", "v1/x/01/obj")]
    assert registry.moves[-1] == ("PENDING_DELETE", "DELETED")
    if status != "PENDING_DELETE":
        assert registry.moves[-2][1] == "PENDING_DELETE"


def test_cutoff_is_now_minus_the_age() -> None:
    registry = FakeRegistry([])
    expire(registry, lambda b, k: None, older_than=dt.timedelta(days=7), now=NOW)  # type: ignore[arg-type]
    assert registry.cutoffs == [NOW - dt.timedelta(days=7)]


@pytest.mark.parametrize("retention_class", ["RC-B", "RC-C"])
def test_only_ephemeral_artifacts_expire(retention_class: str) -> None:
    with pytest.raises(ValueError, match="retained"):
        expire(FakeRegistry([]), lambda b, k: None, retention_class=retention_class)  # type: ignore[arg-type]


def test_non_positive_age_is_refused() -> None:
    with pytest.raises(ValueError):
        expire(FakeRegistry([]), lambda b, k: None, older_than=dt.timedelta(0))  # type: ignore[arg-type]


def test_dry_run_changes_nothing() -> None:
    registry = FakeRegistry([FakeRef("AVAILABLE")])
    deleted: list[Any] = []
    report = expire(registry, lambda b, k: deleted.append(k), dry_run=True, now=NOW)  # type: ignore[arg-type]
    assert report.planned and not registry.moves and not deleted


def test_concurrent_move_is_skipped_and_bytes_kept() -> None:
    registry = FakeRegistry([FakeRef("AVAILABLE")], refuse="DELETE_ELIGIBLE")
    deleted: list[Any] = []
    report = expire(registry, lambda b, k: deleted.append(k), now=NOW)  # type: ignore[arg-type]
    assert report.skipped and not deleted and report.clean


def test_failed_object_delete_leaves_pending_delete_and_reports() -> None:
    registry = FakeRegistry([FakeRef("AVAILABLE")])

    def fail(bucket: str, key: str) -> None:
        raise StoreError("503")

    report = expire(registry, fail, now=NOW)  # type: ignore[arg-type]
    assert not report.clean and "left PENDING_DELETE" in report.failed[0]
    assert ("PENDING_DELETE", "DELETED") not in registry.moves


def test_failed_tombstone_is_reported() -> None:
    registry = FakeRegistry([FakeRef("PENDING_DELETE")], refuse="DELETED")
    report = expire(registry, lambda b, k: None, now=NOW)  # type: ignore[arg-type]
    assert not report.clean and "tombstone not written" in report.failed[0]
