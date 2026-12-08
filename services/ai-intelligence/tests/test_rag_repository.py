from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, cast

from ai_intelligence.rag.ingestion import (
    SemanticUnit,
    prepare_ingestion,
)
from ai_intelligence.rag.models import (
    AuthorityClass,
    Document,
    DocumentLifecycle,
    KnowledgeSource,
    RightsReviewStatus,
    SourceFamily,
    SourceOrigin,
    SourceRights,
)
from ai_intelligence.rag.repository import CorpusRepository
from cap_artifacts import BUCKETS, ArtifactReference, object_key
from cap_rag_corpus_registry import Registry

NOW = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
ARTIFACT_ID = "3f2b6c1e-8d4a-4e7b-9a21-5c0d7e9f1a42"
OBJECT_ID = "9c1d2e3f-4a5b-4c6d-8e7f-0a1b2c3d4e5f"


class Parser:
    version = "fixture-parser/1"

    def parse(self, source_bytes: bytes) -> tuple[SemanticUnit, ...]:
        return (SemanticUnit(("Fixture", "Section 1"), source_bytes.decode()),)


class Normalizer:
    version = "fixture-normalizer/1"

    def normalize(self, units: tuple[SemanticUnit, ...]) -> tuple[SemanticUnit, ...]:
        return units


class FixtureArtifactReader:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def read(self, ref: ArtifactReference) -> bytes:
        return self.content


def raw_artifact(content: bytes) -> ArtifactReference:
    return ArtifactReference.from_dict(
        {
            "schema": "cap.artifact-ref/v1",
            "artifact_id": ARTIFACT_ID,
            "version": 1,
            "artifact_type": "knowledge_document",
            "artifact_class": "SOURCE_CANONICAL",
            "format_version": "text/1",
            "content_type": "text/plain",
            "size_bytes": len(content),
            "checksum": {
                "algorithm": "sha256",
                "value": hashlib.sha256(content).hexdigest(),
            },
            "logical_owner": "ai-intelligence",
            "producer": {"service": "ai-intelligence", "version": "0.1.0"},
            "created_at": "2026-12-08T10:00:00Z",
            "context": {"world_id": None, "simulation_run_id": None, "branch_id": None},
            "classification": "INTERNAL",
            "retention_class": "RC-B",
            "storage": {
                "bucket": BUCKETS["RC-B"],
                "key": object_key("knowledge_document", ARTIFACT_ID, 1, OBJECT_ID),
                "object_id": OBJECT_ID,
            },
            "lifecycle_status": "AVAILABLE",
            "provenance": {"source_artifacts": [], "source_refs": []},
        }
    )


class RegistryDouble:
    def __init__(self) -> None:
        self.source: tuple[Any, Any] | None = None
        self.ingestion: tuple[Any, ...] | None = None
        self.corpus: Any = None

    def register_source(self, source: Any, review: Any) -> bool:
        self.source = (source, review)
        return True

    def save_ingestion(self, document: Any, version: Any, chunks: Any) -> bool:
        self.ingestion = (document, version, chunks)
        return True

    def transition_document_version(self, *args: Any, **kwargs: Any) -> int:
        return 1

    def create_corpus_version(self, corpus: Any, *, created_by: str) -> bool:
        self.corpus = (corpus, created_by)
        return True


def source() -> KnowledgeSource:
    return KnowledgeSource(
        "source-fixture-001",
        SourceFamily.PLATFORM_INTERNAL_DOCUMENTATION,
        SourceOrigin.PROJECT_DOCUMENTATION,
        AuthorityClass.INFORMATIVE_REFERENCE,
        SourceRights(
            status=RightsReviewStatus.APPROVED,
            license_identifier="TEST-ONLY-FIXTURE",
            evidence_reference="fixture://rights-review",
            reviewed_by="fixture-reviewer",
            reviewed_at=NOW,
        ),
    )


def prepared():
    content = b"Synthetic fixture only."
    return prepare_ingestion(
        source=source(),
        document=Document("doc-fixture-001", "source-fixture-001", "Fixture"),
        version="v1",
        raw_artifact_reference=raw_artifact(content),
        artifact_reader=FixtureArtifactReader(content),
        parser=Parser(),
        normalizer=Normalizer(),
        chunk_policy_version="fixture-chunks/1",
        language="en",
        effective_from=NOW,
        effective_to=None,
        ingested_at=NOW,
    )


def repository() -> tuple[CorpusRepository, RegistryDouble]:
    fake = RegistryDouble()
    return CorpusRepository(cast(Registry, fake)), fake


def test_repository_maps_source_review_and_prepared_chunks_to_registry_records() -> (
    None
):
    repo, fake = repository()
    selected_source = source()
    version = prepared()

    assert repo.register_source(selected_source) is True
    assert fake.source is not None
    assert fake.source[0].source_id == selected_source.source_id
    assert fake.source[1].review_id == selected_source.rights.review_id(
        selected_source.source_id
    )

    assert (
        repo.ingest(
            Document("doc-fixture-001", "source-fixture-001", "Fixture"), version
        )
        is True
    )
    assert fake.ingestion is not None
    assert (
        fake.ingestion[1].document_version_id
        == version.document_version.document_version_id
    )
    assert fake.ingestion[2][0].chunk_id == version.chunks[0].chunk_id


def test_repository_lifecycle_and_corpus_binding_preserve_domain_identities() -> None:
    repo, fake = repository()
    draft = prepared().document_version
    reviewed = repo.transition(
        draft,
        DocumentLifecycle.REVIEWED,
        actor="fixture-reviewer",
        evidence_reference="fixture://review",
    )
    assert reviewed.document_version_id == draft.document_version_id
    assert reviewed.lifecycle is DocumentLifecycle.REVIEWED

    corpus = repo.create_corpus_version(
        (reviewed,), created_at=NOW, created_by="fixture-builder"
    )
    assert fake.corpus is not None
    assert fake.corpus[0].corpus_version_id == corpus.corpus_version_id
    assert fake.corpus[1] == "fixture-builder"


def test_rights_review_with_different_timezone_keeps_same_stable_id() -> None:
    selected = source()
    shifted = replace(
        selected.rights,
        reviewed_at=datetime.fromisoformat("2026-12-08T13:00:00+03:00"),
    )

    assert shifted.review_id(selected.source_id) == selected.rights.review_id(
        selected.source_id
    )
