"""TEST-DR-003-003 (REAL): index rebuild drill over real PostgreSQL and Qdrant.

Runs in t1-integration after ``infra/compose/stack.sh up full``: a disposable
database receives the RAG corpus registry migration and a small synthetic
corpus; the drill indexes it into the platform Qdrant, then drills the loss
(``replace``) with the live collection as its own reference and must rebuild an
identical index. The fixture encoder keeps this independent of the BGE-M3
weights; it proves the rebuild path, not NFR-REC-009 final-corpus timing.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from cap_rag_corpus_registry import (
    CorpusVersionRecord,
    DocumentLifecycle,
    DocumentRecord,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
    KnowledgeSourceRecord,
    Registry,
    RightsReviewRecord,
    migrate,
)
from cap_rag_corpus_registry.records import rights_review_identity
from psycopg import sql
from psycopg.conninfo import make_conninfo
from qdrant_client import QdrantClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import index_drill  # noqa: E402

pytestmark = pytest.mark.integration
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
CONTENTS = (
    "Spindle vibration above the alarm limit requires a tool change.",
    "Fluorescent penetrant inspection dwell time is ten minutes.",
    "Heat treatment furnace uniformity survey precedes each campaign.",
)


class FixtureEncoder:
    model_id = "drill-real-fixture"
    model_version = "test-v1"
    dimensions = 4

    def embed(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        return [[1.0, float(len(t) % 7), float(t.count(" ")), 1.0] for t in texts]


@pytest.fixture(scope="module")
def runtime_dsn() -> Iterator[str]:
    admin_dsn = os.environ.get("CI_PG_DSN")
    if not admin_dsn:
        pytest.fail("CI_PG_DSN is required")
    name = "rag_drill_test_" + uuid.uuid4().hex[:12]
    migration_role, runtime_role = name + "_migration", name + "_runtime"
    passwords = {r: secrets.token_urlsafe(24) for r in (migration_role, runtime_role)}
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        try:
            for role, password in passwords.items():
                admin.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            admin.execute(
                sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                    sql.Identifier(name), sql.Identifier(migration_role)
                )
            )
            migration_dsn = make_conninfo(
                admin_dsn,
                dbname=name,
                user=migration_role,
                password=passwords[migration_role],
            )
            assert migrate(migration_dsn, runtime_role) is True
            yield make_conninfo(
                admin_dsn,
                dbname=name,
                user=runtime_role,
                password=passwords[runtime_role],
            )
        finally:
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(name)
                )
            )
            for role in passwords:
                admin.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                )


def _seed(registry: Registry) -> CorpusVersionRecord:
    suffix = uuid.uuid4().hex
    source_id = f"source-drill-{suffix}"
    document_id = f"document-drill-{suffix}"
    source = KnowledgeSourceRecord(
        source_id,
        "PLATFORM_INTERNAL_DOCUMENTATION",
        "PROJECT_DOCUMENTATION",
        "INFORMATIVE_REFERENCE",
    )
    review_id = rights_review_identity(
        source_id,
        "APPROVED",
        "TEST-ONLY",
        None,
        "fixture://rights",
        "fixture-reviewer",
        NOW,
    )
    review = RightsReviewRecord(
        review_id,
        source_id,
        "APPROVED",
        "TEST-ONLY",
        None,
        "fixture://rights",
        "fixture-reviewer",
        NOW,
    )
    version = DocumentVersionRecord(
        document_id=document_id,
        version="v1",
        title="Synthetic drill fixture",
        source_id=source_id,
        source_family=source.family,
        source_origin=source.origin,
        authority_class=source.authority_class,
        rights_review_id=review_id,
        rights_status="APPROVED",
        license_identifier="TEST-ONLY",
        terms_reference=None,
        rights_evidence_reference="fixture://rights",
        rights_reviewed_by="fixture-reviewer",
        rights_reviewed_at=NOW,
        effective_from=NOW,
        effective_to=None,
        lifecycle=DocumentLifecycle.DRAFT,
        language="en",
        content_sha256=hashlib.sha256(" ".join(CONTENTS).encode()).hexdigest(),
        ingested_at=NOW,
        raw_artifact_reference=f"fixture://raw/{suffix}",
        parser_version="fixture-parser/1",
        normalizer_version="fixture-normalizer/1",
        chunk_policy_version="fixture-chunks/1",
    )
    chunks = []
    for ordinal, text in enumerate(CONTENTS):
        sha = hashlib.sha256(text.encode()).hexdigest()
        section = ("Procedure", f"Step {ordinal + 1}")
        identity = json.dumps(
            [version.document_version_id, section, sha, 0],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        chunks.append(
            KnowledgeChunkRecord(
                f"kc_{hashlib.sha256(identity).hexdigest()}",
                version.document_version_id,
                section,
                ordinal,
                0,
                text,
                sha,
                f"step:{ordinal + 1}",
                version.chunk_policy_version,
            )
        )
    registry.register_source(source, review)
    registry.save_ingestion(
        DocumentRecord(document_id, source_id, version.title), version, tuple(chunks)
    )
    for current, target in (
        (DocumentLifecycle.DRAFT, DocumentLifecycle.REVIEWED),
        (DocumentLifecycle.REVIEWED, DocumentLifecycle.ACTIVE),
    ):
        registry.transition_document_version(
            version.document_version_id,
            expected_status=current,
            target_status=target,
            actor="fixture-reviewer",
            evidence_reference="fixture://lifecycle",
        )
    active = replace(version, lifecycle=DocumentLifecycle.ACTIVE)
    corpus = CorpusVersionRecord.from_document_versions((active,), NOW)
    assert registry.create_corpus_version(corpus, created_by="fixture-builder") is True
    return corpus


def test_real_registry_rebuild_and_loss_drill(runtime_dsn: str) -> None:
    url, api_key = (
        os.environ.get("CAP_QDRANT_URL"),
        os.environ.get("CAP_QDRANT_API_KEY"),
    )
    if not url or not api_key:
        pytest.fail("CAP_QDRANT_URL and CAP_QDRANT_API_KEY are required")
    seed = Registry.connect(runtime_dsn)
    try:
        corpus = _seed(seed)
    finally:
        seed.close()
    client = QdrantClient(url=url, api_key=api_key, timeout=30)
    reader = index_drill.PostgresRegistry(runtime_dsn)
    collection = None
    try:
        common = {
            "registry": reader,
            "corpus_version_id": corpus.corpus_version_id,
            "encoder": FixtureEncoder(),
            "target": client,
            "expected_profile_id": None,
            "final_corpus": None,
            "source_revision": "c" * 40,
            "environment_id": "ci-integration",
            "release_id": "REL-ci-integration",
        }
        initial = index_drill.drill(**common, reference=None, replace=False)
        collection = initial["scope"]["collection_name"]
        assert initial["validation_result"] == "PASS", initial["checks"]
        assert initial["rebuild"]["indexed_count"] == len(CONTENTS)

        drilled = index_drill.drill(**common, reference=client, replace=True)
        assert drilled["validation_result"] == "PASS", drilled["checks"]
        fps = drilled["fingerprints"]
        assert fps["reference"] == fps["rebuilt"] == initial["fingerprints"]["rebuilt"]
        assert drilled["rebuild"]["run_id"] == initial["rebuild"]["run_id"]
    finally:
        reader.close()
        if collection is not None and client.collection_exists(collection):
            client.delete_collection(collection)
        client.close()
