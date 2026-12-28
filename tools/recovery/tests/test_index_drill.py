"""TEST-DR-003-003: retrieval index rebuild drill (RES-IDXREBUILD-001, NFR-REC-009)."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator, Sequence
from dataclasses import fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from qdrant_client import QdrantClient, models

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import index_drill  # noqa: E402
from cap_rag_corpus_registry.records import (  # noqa: E402
    CorpusVersionRecord,
    DocumentLifecycle,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
    rights_review_identity,
)

NOW = datetime(2026, 12, 20, tzinfo=UTC)
REVISION = "a" * 40
CONTENTS = (
    "spindle vibration limit for titanium finish machining",
    "fluorescent penetrant inspection dwell time procedure",
)


class FixtureEncoder:
    model_id = "drill-fixture"
    model_version = "test-v1"
    dimensions = 3

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return [[1.0, float(len(text) % 5), 1.0] for text in texts]


def _version() -> DocumentVersionRecord:
    reviewed = NOW - timedelta(days=2)
    source_id = "source_drill_fixture"
    return DocumentVersionRecord(
        document_id="doc_drill_fixture",
        version="v1",
        title="Drill fixture",
        source_id=source_id,
        source_family="EQUIPMENT_MANUALS",
        source_origin="PUBLIC_REFERENCE",
        authority_class="REFERENCE_MANUAL",
        rights_review_id=rights_review_identity(
            source_id,
            "APPROVED",
            "TEST-ONLY",
            None,
            "fixture://rights",
            "reviewer",
            reviewed,
        ),
        rights_status="APPROVED",
        license_identifier="TEST-ONLY",
        terms_reference=None,
        rights_evidence_reference="fixture://rights",
        rights_reviewed_by="reviewer",
        rights_reviewed_at=reviewed,
        effective_from=NOW - timedelta(days=1),
        effective_to=None,
        lifecycle=DocumentLifecycle.ACTIVE,
        language="en",
        content_sha256=hashlib.sha256(b"drill source").hexdigest(),
        ingested_at=NOW - timedelta(days=1),
        raw_artifact_reference="fixture://drill-source",
        parser_version="fixture-parser/1",
        normalizer_version="fixture-normalizer/1",
        chunk_policy_version="fixture-chunks/1",
    )


def _chunk(
    version: DocumentVersionRecord, ordinal: int, content: str
) -> KnowledgeChunkRecord:
    sha = hashlib.sha256(content.encode()).hexdigest()
    section = ("procedure", str(ordinal))
    identity = json.dumps(
        [version.document_version_id, section, sha, 0], separators=(",", ":")
    ).encode()
    return KnowledgeChunkRecord(
        chunk_id=f"kc_{hashlib.sha256(identity).hexdigest()}",
        document_version_id=version.document_version_id,
        section_path=section,
        ordinal=ordinal,
        identity_occurrence=0,
        content=content,
        content_sha256=sha,
        source_location=f"page:{ordinal + 1}",
        chunk_policy_version="fixture-chunks/1",
    )


class FakeRegistry:
    """Rows shaped like the registry's SELECTs."""

    def __init__(self) -> None:
        version = _version()
        self.corpus = CorpusVersionRecord.from_document_versions((version,), NOW)
        self.version_row: dict[str, Any] = {
            f.name: getattr(version, f.name) for f in fields(version)
        }
        self.version_row["lifecycle"] = version.lifecycle.value
        self.version_row["document_version_id"] = version.document_version_id
        self.chunk_rows = [
            {f.name: getattr(c, f.name) for f in fields(c)}
            | {"section_path": list(c.section_path)}
            for c in (_chunk(version, i, text) for i, text in enumerate(CONTENTS))
        ]
        self.members: tuple[str, ...] | None = self.corpus.document_version_ids
        self.missing_version = False

    @property
    def chunk_ids(self) -> list[str]:
        return sorted(row["chunk_id"] for row in self.chunk_rows)

    def corpus_members(self, corpus_version_id: str) -> tuple[str, ...] | None:
        return (
            self.members if corpus_version_id == self.corpus.corpus_version_id else None
        )

    def corpus_row(self, corpus_version_id: str) -> dict[str, Any] | None:
        if corpus_version_id != self.corpus.corpus_version_id:
            return None
        return {"content_sha256": self.corpus.content_sha256, "created_at": NOW}

    def get_document_version(self, document_version_id: str) -> dict[str, Any] | None:
        if self.missing_version:
            return None
        return dict(self.version_row)

    def list_chunks(self, document_version_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.chunk_rows]


@pytest.fixture
def registry() -> FakeRegistry:
    return FakeRegistry()


@pytest.fixture
def target() -> Iterator[QdrantClient]:
    client = QdrantClient(":memory:")
    yield client
    client.close()


def run(registry: FakeRegistry, target: QdrantClient, **changes: Any) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "registry": registry,
        "corpus_version_id": registry.corpus.corpus_version_id,
        "encoder": FixtureEncoder(),
        "target": target,
        "reference": None,
        "replace": False,
        "expected_profile_id": None,
        "final_corpus": None,
        "source_revision": REVISION,
        "environment_id": "test",
        "release_id": "rel-test",
    }
    kwargs.update(changes)
    return index_drill.drill(**kwargs)


def _profile(registry: FakeRegistry) -> Any:
    snapshot = index_drill.load_snapshot(registry, registry.corpus.corpus_version_id)
    return index_drill.derive_profile(snapshot, FixtureEncoder())[1]


def test_rebuilds_exact_canonical_chunks_from_the_registry(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    record = run(registry, target)
    assert record["validation_result"] == "PASS", record["checks"]
    assert record["schema"] == "cap.rebuild-drill/v1"
    assert record["drill_type"] == "RES-IDXREBUILD-001"
    assert record["rebuild"]["chunk_count"] == record["rebuild"]["indexed_count"] == 2
    assert record["scale"]["measurement_status"] == "NOT_FINAL_CORPUS"
    assert not any("NFR-REC-009" in c["check"] for c in record["checks"])
    profile = _profile(registry)
    assert record["scope"]["profile_id"] == profile.profile_id
    assert index_drill.fingerprint(target, profile)["chunk_ids"] == registry.chunk_ids
    text = json.dumps(record)
    assert not any(content in text for content in CONTENTS)


def test_runtime_profile_mismatch_fails(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    ok = run(registry, target, expected_profile_id=_profile(registry).profile_id)
    assert ok["validation_result"] == "PASS"
    bad = run(registry, QdrantClient(":memory:"), expected_profile_id="rp_" + "0" * 64)
    assert bad["validation_result"] == "FAIL"


def test_rebuild_matches_a_reference_index(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    reference = QdrantClient(":memory:")
    assert run(registry, reference)["validation_result"] == "PASS"
    record = run(registry, target, reference=reference)
    assert record["validation_result"] == "PASS", record["checks"]
    fps = record["fingerprints"]
    assert fps["reference"] == fps["rebuilt"]


def test_diverged_reference_index_fails(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    reference = QdrantClient(":memory:")
    run(registry, reference)
    profile = _profile(registry)
    point = reference.scroll(profile.collection_name, limit=1)[0][0]
    reference.set_payload(
        profile.collection_name, payload={"content_sha256": "0" * 64}, points=[point.id]
    )
    record = run(registry, target, reference=reference)
    failed = [c["check"] for c in record["checks"] if c["result"] == "FAIL"]
    assert failed == ["rebuilt index equals the reference index"]


def test_existing_target_collection_needs_replace(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    run(registry, target)
    profile = _profile(registry)
    stale = models.PointStruct(
        id="00000000-0000-0000-0000-000000000001",
        vector={"dense": [1.0, 0.0, 0.0]},
        payload={
            "corpus_version_id": profile.corpus_version_id,
            "chunk_id": "kc_stale",
        },
    )
    target.upsert(profile.collection_name, points=[stale])
    with pytest.raises(index_drill.Unreadable):
        run(registry, target)
    record = run(registry, target, replace=True)
    assert record["validation_result"] == "PASS", record["checks"]
    assert index_drill.fingerprint(target, profile)["chunk_ids"] == registry.chunk_ids


def test_tampered_registry_chunk_fails(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    registry.chunk_rows[0]["content"] = "edited after ingestion"
    record = run(registry, target)
    assert record["validation_result"] == "FAIL"
    assert "hash" in record["checks"][0]["error"]
    assert record["rebuild"] is None


def test_missing_document_version_fails(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    registry.missing_version = True
    assert run(registry, target)["validation_result"] == "FAIL"


def test_unknown_corpus_is_unreadable(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    with pytest.raises(index_drill.Unreadable):
        run(registry, target, corpus_version_id="cv_" + "0" * 64)


def test_short_source_revision_fails(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    assert run(registry, target, source_revision="abc")["validation_result"] == "FAIL"


@pytest.mark.parametrize(("seconds", "verdict"), [(120.0, "PASS"), (3601.0, "FAIL")])
def test_final_corpus_judges_the_60_minute_target(
    registry: FakeRegistry, target: QdrantClient, seconds: float, verdict: str
) -> None:
    ticks = iter([0.0, seconds])
    record = run(
        registry, target, final_corpus="corpus-final-v1", perf=lambda: next(ticks)
    )
    assert record["scale"]["measurement_status"] == "MEASURED"
    assert record["rebuild_elapsed_s"] == seconds
    assert record["validation_result"] == verdict


def test_cli_requires_the_registry_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CAP_RAG_RUNTIME_DSN", raising=False)
    with pytest.raises(SystemExit) as exc:
        index_drill.main(
            [
                "--corpus-version-id",
                "cv_x",
                "--target-qdrant-url",
                "http://x",
                "--release-id",
                "r",
            ]
        )
    assert exc.value.code == 2


def test_runtime_retrieval_settings_change_the_profile_not_the_index(
    registry: FakeRegistry, target: QdrantClient
) -> None:
    options = index_drill.runtime_profile_options(
        {"CAP_RAG_RETRIEVAL_MODE": "DENSE", "CAP_RAG_TOP_K": "3"}
    )
    snapshot = index_drill.load_snapshot(registry, registry.corpus.corpus_version_id)
    dense = index_drill.derive_profile(snapshot, FixtureEncoder(), options)[1]
    hybrid = _profile(registry)
    assert dense.profile_id != hybrid.profile_id
    assert dense.collection_name == hybrid.collection_name
    mismatch = run(registry, target, expected_profile_id=dense.profile_id)
    assert mismatch["validation_result"] == "FAIL"
    record = run(
        registry,
        QdrantClient(":memory:"),
        expected_profile_id=dense.profile_id,
        profile_options=options,
    )
    assert record["validation_result"] == "PASS", record["checks"]
    assert record["scope"]["retrieval_mode"] == "DENSE"


def test_runtime_defaults_match_the_drill_default(registry: FakeRegistry) -> None:
    snapshot = index_drill.load_snapshot(registry, registry.corpus.corpus_version_id)
    defaults = index_drill.runtime_profile_options({})
    assert (
        index_drill.derive_profile(snapshot, FixtureEncoder(), defaults)[1].profile_id
        == _profile(registry).profile_id
    )
