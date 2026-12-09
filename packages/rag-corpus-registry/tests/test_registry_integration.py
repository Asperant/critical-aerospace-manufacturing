"""Restricted corpus registry acceptance against a disposable real PostgreSQL."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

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
    RegistryError,
    RightsReviewRecord,
    StaleLifecycleError,
    migrate,
)
from cap_rag_corpus_registry.records import rights_review_identity
from psycopg import sql
from psycopg.conninfo import make_conninfo

pytestmark = pytest.mark.integration
NOW = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


@dataclass(frozen=True)
class Database:
    admin_dsn: str
    migration_dsn: str
    runtime_dsn: str
    runtime_role: str


@pytest.fixture(scope="module")
def database() -> Iterator[Database]:
    admin_dsn = os.environ.get("CAP_RAG_PG_DSN")
    if not admin_dsn or os.environ.get("CAP_RAG_CORPUS_TEST_DISPOSABLE") != "1":
        pytest.fail("CAP_RAG_PG_DSN and CAP_RAG_CORPUS_TEST_DISPOSABLE=1 are required")
    name = "rag_corpus_test_" + uuid.uuid4().hex[:12]
    migration_role, runtime_role = name + "_migration", name + "_runtime"
    passwords = {
        migration_role: secrets.token_urlsafe(24),
        runtime_role: secrets.token_urlsafe(24),
    }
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
            yield Database(
                admin_dsn=make_conninfo(admin_dsn, dbname=name),
                migration_dsn=make_conninfo(
                    admin_dsn,
                    dbname=name,
                    user=migration_role,
                    password=passwords[migration_role],
                ),
                runtime_dsn=make_conninfo(
                    admin_dsn,
                    dbname=name,
                    user=runtime_role,
                    password=passwords[runtime_role],
                ),
                runtime_role=runtime_role,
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


@pytest.fixture(scope="module")
def registry(database: Database) -> Iterator[Registry]:
    assert migrate(database.migration_dsn, database.runtime_role) is True
    result = Registry.connect(database.runtime_dsn)
    yield result
    result.close()


def record_set(
    *, suffix: str | None = None
) -> tuple[
    KnowledgeSourceRecord,
    RightsReviewRecord,
    DocumentRecord,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
]:
    suffix = suffix or uuid.uuid4().hex
    source_id = f"source-test-{suffix}"
    document_id = f"document-test-{suffix}"
    source = KnowledgeSourceRecord(
        source_id,
        "PLATFORM_INTERNAL_DOCUMENTATION",
        "PROJECT_DOCUMENTATION",
        "INFORMATIVE_REFERENCE",
    )
    status = "APPROVED"
    reviewed_at = NOW
    license_id = "TEST-ONLY-FIXTURE"
    evidence = "fixture://rights-review"
    reviewer = "fixture-reviewer"
    review_id = rights_review_identity(
        source_id, status, license_id, None, evidence, reviewer, reviewed_at
    )
    review = RightsReviewRecord(
        review_id,
        source_id,
        status,
        license_id,
        None,
        evidence,
        reviewer,
        reviewed_at,
    )
    content = f"synthetic test fixture {suffix}"
    version = DocumentVersionRecord(
        document_id=document_id,
        version="v1",
        title="Test fixture only",
        source_id=source_id,
        source_family=source.family,
        source_origin=source.origin,
        authority_class=source.authority_class,
        rights_review_id=review_id,
        rights_status="APPROVED",
        license_identifier=license_id,
        terms_reference=None,
        rights_evidence_reference=evidence or "fixture://not-approved",
        rights_reviewed_by=reviewer or "fixture-reviewer",
        rights_reviewed_at=reviewed_at or NOW,
        effective_from=NOW,
        effective_to=None,
        lifecycle=DocumentLifecycle.DRAFT,
        language="en",
        content_sha256=hashlib.sha256(content.encode()).hexdigest(),
        ingested_at=NOW,
        raw_artifact_reference=f"fixture://raw/{suffix}",
        parser_version="fixture-parser/1",
        normalizer_version="fixture-normalizer/1",
        chunk_policy_version="fixture-chunk-policy/1",
    )
    chunk_text = f"Synthetic section {suffix}."
    chunk_hash = hashlib.sha256(chunk_text.encode()).hexdigest()
    identity = hashlib.sha256(
        json.dumps(
            [version.document_version_id, ("Fixture", "Section 1"), chunk_hash, 0],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    chunk = KnowledgeChunkRecord(
        f"kc_{identity}",
        version.document_version_id,
        ("Fixture", "Section 1"),
        0,
        0,
        chunk_text,
        chunk_hash,
        "section:1",
        version.chunk_policy_version,
    )
    return (
        source,
        review,
        DocumentRecord(document_id, source_id, "Test fixture only"),
        version,
        chunk,
    )


def ingest(
    registry: Registry,
    records: tuple[
        KnowledgeSourceRecord,
        RightsReviewRecord,
        DocumentRecord,
        DocumentVersionRecord,
        KnowledgeChunkRecord,
    ],
) -> DocumentVersionRecord:
    source, rights, document, version, chunk = records
    registry.register_source(source, rights)
    registry.save_ingestion(document, version, (chunk,))
    return version


def test_migration_replay_and_runtime_role_are_restricted(
    database: Database, registry: Registry
) -> None:
    assert migrate(database.migration_dsn, database.runtime_role) is False
    for statement in (
        "DELETE FROM rag.knowledge_source",
        "UPDATE rag.document_version SET content_sha256 = repeat('0', 64)",
        "DELETE FROM rag.source_rights_review",
        "CREATE TABLE rag.intruder (value integer)",
        "DROP TABLE rag.document_version",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            registry.conn.execute(statement)


def test_source_version_chunk_persistence_is_write_once_and_idempotent(
    registry: Registry,
) -> None:
    records = record_set()
    version = ingest(registry, records)
    stored = registry.get_document_version(version.document_version_id)
    assert stored is not None and stored["lifecycle"] == "DRAFT"
    assert registry.list_chunks(version.document_version_id)[0]["content"].startswith(
        "Synthetic section"
    )

    assert registry.register_source(records[0], records[1]) is False
    registry.save_ingestion(records[2], version, (records[4],))

    changed = replace(
        version,
        content_sha256=hashlib.sha256(b"different immutable bytes").hexdigest(),
    )
    with pytest.raises(RegistryError, match="different content or provenance"):
        registry.save_ingestion(records[2], changed, (records[4],))


def test_database_rejects_a_document_version_with_stale_rights(
    registry: Registry,
) -> None:
    records = record_set()
    source, review, document, version, chunk = records
    pending_id = rights_review_identity(
        source.source_id, "PENDING", None, None, None, None, None
    )
    pending = RightsReviewRecord(
        pending_id, source.source_id, "PENDING", None, None, None, None, None
    )
    registry.register_source(source, pending)

    with pytest.raises(RegistryError, match="current approved source rights review"):
        registry.save_ingestion(document, version, (chunk,))
    assert registry.get_document_version(version.document_version_id) is None


def test_rights_revocation_is_append_only_and_blocks_new_versions(
    registry: Registry,
) -> None:
    records = record_set()
    source, approved, document, version, chunk = records
    registry.register_source(source, approved)
    revoked_at = NOW + timedelta(minutes=1)
    prohibited_id = rights_review_identity(
        source.source_id,
        "PROHIBITED",
        approved.license_identifier,
        None,
        "fixture://revocation",
        "fixture-reviewer",
        revoked_at,
    )
    prohibited = RightsReviewRecord(
        prohibited_id,
        source.source_id,
        "PROHIBITED",
        approved.license_identifier,
        None,
        "fixture://revocation",
        "fixture-reviewer",
        revoked_at,
    )
    assert (
        registry.record_rights_review(
            source.source_id, prohibited, expected_current_review_id=approved.review_id
        )
        is True
    )
    with pytest.raises(RegistryError, match="current approved source rights review"):
        registry.save_ingestion(document, version, (chunk,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        registry.conn.execute(
            "UPDATE rag.source_rights_review SET status = 'APPROVED' WHERE review_id = %s",
            (prohibited.review_id,),
        )


def test_lifecycle_transition_is_bound_to_actor_evidence_and_expected_state(
    registry: Registry,
) -> None:
    version = ingest(registry, record_set())
    event_seq = registry.transition_document_version(
        version.document_version_id,
        expected_status=DocumentLifecycle.DRAFT,
        target_status=DocumentLifecycle.REVIEWED,
        actor="fixture-reviewer",
        evidence_reference="fixture://reviewed",
    )
    assert event_seq == 1
    stored = registry.get_document_version(version.document_version_id)
    assert stored is not None and stored["lifecycle"] == "REVIEWED"
    assert (
        registry.list_lifecycle_events(version.document_version_id)[0]["actor"]
        == "fixture-reviewer"
    )

    with pytest.raises(StaleLifecycleError):
        registry.transition_document_version(
            version.document_version_id,
            expected_status=DocumentLifecycle.DRAFT,
            target_status=DocumentLifecycle.REVIEWED,
            actor="fixture-reviewer",
            evidence_reference="fixture://stale",
        )
    with pytest.raises(RegistryError, match="not allowed"):
        registry.transition_document_version(
            version.document_version_id,
            expected_status=DocumentLifecycle.REVIEWED,
            target_status=DocumentLifecycle.SUPERSEDED,
            actor="fixture-reviewer",
            evidence_reference="fixture://illegal",
        )


def test_corpus_snapshot_is_exact_sorted_and_requires_current_eligible_rights(
    registry: Registry,
) -> None:
    versions = []
    for records in (record_set(), record_set()):
        version = ingest(registry, records)
        registry.transition_document_version(
            version.document_version_id,
            expected_status=DocumentLifecycle.DRAFT,
            target_status=DocumentLifecycle.REVIEWED,
            actor="fixture-reviewer",
            evidence_reference="fixture://reviewed",
        )
        versions.append(replace(version, lifecycle=DocumentLifecycle.REVIEWED))
    corpus = CorpusVersionRecord.from_document_versions(tuple(versions), NOW)

    assert registry.create_corpus_version(corpus, created_by="fixture-builder") is True
    assert (
        registry.corpus_members(corpus.corpus_version_id) == corpus.document_version_ids
    )
    assert registry.create_corpus_version(corpus, created_by="fixture-builder") is False

    draft = ingest(registry, record_set())
    member_bytes = json.dumps(
        [draft.document_version_id], separators=(",", ":")
    ).encode()
    member_digest = hashlib.sha256(member_bytes).hexdigest()
    invalid = CorpusVersionRecord(
        corpus_version_id=f"cv_{member_digest}",
        document_version_ids=(draft.document_version_id,),
        content_sha256=member_digest,
        created_at=NOW,
    )
    with pytest.raises(RegistryError, match="unreviewed or ineligible"):
        registry.create_corpus_version(invalid, created_by="fixture-builder")
