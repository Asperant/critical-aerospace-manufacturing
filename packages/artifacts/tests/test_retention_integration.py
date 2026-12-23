"""RC-D expiry against REAL PostgreSQL and SeaweedFS (WP-OBJ-002, NFR-RES-006).

Same disposable database and infra-profile object store as the registry suite;
missing infrastructure fails, it never skips.
"""

from __future__ import annotations

import datetime as dt

import pytest
import test_registry_integration as base
from cap_artifacts import ArtifactReference, ArtifactStore
from cap_artifacts.registry import Registry, check_consistency
from cap_artifacts.retention import expire

pytestmark = pytest.mark.integration

# The registry suite's disposable database and object store (fresh per module).
database = base.database
registry = base.registry
store = base.store
put = base.put

LATER = dt.timedelta(days=8)


def ephemeral(store: ArtifactStore, data: bytes) -> ArtifactReference:
    return put(store, data, artifact_class="TEMPORARY_STAGING", retention_class="RC-D")


def location(ref: ArtifactReference) -> tuple[str, str]:
    storage = ref.data["storage"]
    return storage["bucket"], storage["key"]


def status(registry: Registry, ref: ArtifactReference) -> str:
    current = registry.get(ref.artifact_id, ref.data["version"])
    assert current is not None
    return current.lifecycle_status


def test_expired_ephemeral_bytes_are_deleted_and_tombstoned(
    store: ArtifactStore, registry: Registry
) -> None:
    old = ephemeral(store, b"staging bytes")
    critical = put(store, b"critical bytes")  # RC-B
    assert status(registry, old) == "AVAILABLE"

    fresh = expire(registry, store.client.delete_object)
    assert old.artifact_id not in " ".join(fresh.deleted)  # younger than 7 days: kept
    assert store.client.head_object(*location(old)) is not None

    report = expire(
        registry, store.client.delete_object, now=dt.datetime.now(dt.UTC) + LATER
    )
    assert report.clean and any(old.artifact_id in d for d in report.deleted)
    assert status(registry, old) == "DELETED"
    assert store.client.head_object(*location(old)) is None
    # RC-B never expires and stays readable.
    assert status(registry, critical) == "AVAILABLE"
    assert store.read(critical) == b"critical bytes"
    # A tombstone is not missing bytes and the deleted object is not an orphan.
    consistency = check_consistency(registry, store.client.iter_keys)
    key = location(old)[1]
    assert not any(
        key in item for item in consistency.missing_bytes + consistency.orphan_objects
    )


def test_interrupted_expiry_is_resumed_whatever_its_age(
    store: ArtifactStore, registry: Registry
) -> None:
    ref = ephemeral(store, b"interrupted")
    for step in ("DELETE_ELIGIBLE", "PENDING_DELETE"):
        ref = registry.transition(registry.get(ref.artifact_id, 1) or ref, step)
    report = expire(registry, store.client.delete_object)  # now: the row is minutes old
    assert any(ref.artifact_id in d for d in report.deleted)
    assert status(registry, ref) == "DELETED"
    assert store.client.head_object(*location(ref)) is None


def test_dry_run_changes_neither_registry_nor_bytes(
    store: ArtifactStore, registry: Registry
) -> None:
    ref = ephemeral(store, b"dry run")
    report = expire(
        registry,
        store.client.delete_object,
        now=dt.datetime.now(dt.UTC) + LATER,
        dry_run=True,
    )
    assert any(ref.artifact_id in p for p in report.planned)
    assert status(registry, ref) == "AVAILABLE"
    assert store.read(ref) == b"dry run"
