"""Restricted PostgreSQL persistence for governed corpus metadata.

The runtime role has no DDL or DELETE authority. Rights reviews and corpus
snapshots are append-only; published document identity, content and provenance
are immutable, with lifecycle changes recorded separately.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from importlib.resources import files
from typing import Any, LiteralString, cast

import psycopg
from psycopg import errors, sql
from psycopg.rows import DictRow, dict_row

from cap_rag_corpus_registry.records import (
    CorpusVersionRecord,
    DocumentLifecycle,
    DocumentRecord,
    DocumentVersionRecord,
    KnowledgeChunkRecord,
    KnowledgeSourceRecord,
    RightsReviewRecord,
)

VERSION = "0001_corpus_registry"
SCHEMA = "rag"
LOCK_KEY = 731_401
RUNTIME_TABLES: dict[str, LiteralString] = {
    "knowledge_source": "SELECT, INSERT",
    "source_rights_review": "SELECT, INSERT",
    "document": "SELECT, INSERT",
    "document_version": "SELECT, INSERT",
    "knowledge_chunk": "SELECT, INSERT",
    "document_lifecycle_event": "SELECT",
    "corpus_version": "SELECT",
    "corpus_version_member": "SELECT",
}


class RegistryError(RuntimeError):
    """The corpus registry refused an operation or is misconfigured."""


class DuplicateRecordError(RegistryError):
    """An immutable identity is already bound to different metadata or content."""


class StaleLifecycleError(RegistryError):
    """The expected document lifecycle state is no longer current."""


def _connect(dsn: str) -> psycopg.Connection[DictRow]:
    if not dsn.strip():
        raise RegistryError("explicit RAG corpus registry DSN required")
    conn = psycopg.Connection[DictRow].connect(
        dsn, row_factory=dict_row, connect_timeout=10
    )
    try:
        conn.execute("SET search_path TO pg_catalog")
        conn.execute("SET TIME ZONE 'UTC'")
        _require_restricted(conn, conn.info.user)
        conn.commit()
    except Exception:
        conn.close()
        raise
    return conn


def _require_restricted(conn: psycopg.Connection[DictRow], role: str) -> None:
    row = conn.execute(
        "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
        "FROM pg_catalog.pg_roles WHERE rolname = %s",
        (role,),
    ).fetchone()
    if row is None or any(row.values()):
        raise RegistryError("registry role is missing or has administrative privileges")


def migrate(migration_dsn: str, runtime_role: str) -> bool:
    """Apply the schema; return False only for a matching migration replay."""
    source = (
        files("cap_rag_corpus_registry")
        .joinpath(f"migrations/{VERSION}.sql")
        .read_text("utf-8")
    )
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    with _connect(migration_dsn) as conn, conn.transaction():
        conn.execute("SELECT pg_catalog.pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        _require_restricted(conn, runtime_role)
        if runtime_role == conn.info.user:
            raise RegistryError("migration and runtime roles must differ")
        member = conn.execute(
            "SELECT pg_catalog.pg_has_role(%s, current_user, 'MEMBER') AS member",
            (runtime_role,),
        ).fetchone()
        if member is None or member["member"]:
            raise RegistryError("runtime must not inherit the migration identity")
        owner = conn.execute(
            "SELECT pg_catalog.pg_get_userbyid(nspowner) AS owner "
            "FROM pg_catalog.pg_namespace WHERE nspname = %s",
            (SCHEMA,),
        ).fetchone()
        if owner is not None and owner["owner"] != conn.info.user:
            raise RegistryError("RAG schema has an unexpected owner")
        ledger = conn.execute(
            "SELECT pg_catalog.to_regclass('rag.schema_migration') AS relation"
        ).fetchone()
        if ledger is not None and ledger["relation"]:
            applied = conn.execute(
                "SELECT version, sha256, runtime_role FROM rag.schema_migration"
            ).fetchall()
            expected = [
                {"version": VERSION, "sha256": digest, "runtime_role": runtime_role}
            ]
            if applied != expected:
                raise RegistryError("migration ledger/version/checksum mismatch")
            return False

        conn.execute(cast(Any, source.encode("utf-8")))
        conn.execute(
            "INSERT INTO rag.schema_migration (version, sha256, runtime_role) "
            "VALUES (%s, %s, %s)",
            (VERSION, digest, runtime_role),
        )
        role = sql.Identifier(runtime_role)
        conn.execute(sql.SQL("GRANT USAGE ON SCHEMA rag TO {}").format(role))
        for table, privileges in RUNTIME_TABLES.items():
            conn.execute(
                sql.SQL("GRANT " + privileges + " ON TABLE rag.{} TO {}").format(
                    sql.Identifier(table), role
                )
            )
        conn.execute(
            sql.SQL(
                "GRANT UPDATE (current_rights_review_id) "
                "ON TABLE rag.knowledge_source TO {}"
            ).format(role)
        )
        conn.execute(
            sql.SQL(
                "GRANT EXECUTE ON FUNCTION "
                "rag.transition_document_version(text, text, text, text, text) TO {}"
            ).format(role)
        )
        conn.execute(
            sql.SQL(
                "GRANT EXECUTE ON FUNCTION "
                "rag.create_corpus_version(text, text, timestamptz, text, text[]) TO {}"
            ).format(role)
        )
    return True


def _db_error(exc: psycopg.Error, operation: str) -> RegistryError:
    detail = getattr(getattr(exc, "diag", None), "message_primary", None)
    return RegistryError(f"{operation} refused by PostgreSQL: {detail or exc.sqlstate}")


class Registry:
    """Runtime access to canonical corpus metadata with no DDL or hard delete."""

    def __init__(self, conn: psycopg.Connection[DictRow]) -> None:
        self.conn = conn

    @classmethod
    def connect(cls, dsn: str) -> Registry:
        conn = _connect(dsn)
        try:
            row = conn.execute(
                "SELECT pg_catalog.pg_get_userbyid(nspowner) AS owner, "
                "pg_catalog.has_schema_privilege(current_user, oid, 'CREATE') AS ddl "
                "FROM pg_catalog.pg_namespace WHERE nspname = %s",
                (SCHEMA,),
            ).fetchone()
            if row is None or row["ddl"] or row["owner"] == conn.info.user:
                raise RegistryError(
                    "runtime requires an existing, separately owned RAG schema"
                )
            conn.commit()
        except Exception:
            conn.close()
            raise
        conn.autocommit = True
        return cls(conn)

    def close(self) -> None:
        self.conn.close()

    def register_source(
        self, source: KnowledgeSourceRecord, review: RightsReviewRecord
    ) -> bool:
        """Insert source metadata and its initial rights review exactly once."""
        if source.source_id != review.source_id:
            raise RegistryError("rights review references a different KnowledgeSource")
        with self.conn.transaction():
            self.conn.execute(
                "INSERT INTO rag.knowledge_source (source_id, family, origin, authority_class) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (source_id) DO NOTHING",
                (
                    source.source_id,
                    source.family,
                    source.origin,
                    source.authority_class,
                ),
            )
            row = self.conn.execute(
                "SELECT source_id, family, origin, authority_class, current_rights_review_id "
                "FROM rag.knowledge_source WHERE source_id = %s FOR UPDATE",
                (source.source_id,),
            ).fetchone()
            if row is None:
                raise RegistryError(
                    "KnowledgeSource could not be read after registration"
                )
            if (row["family"], row["origin"], row["authority_class"]) != (
                source.family,
                source.origin,
                source.authority_class,
            ):
                raise DuplicateRecordError(
                    "KnowledgeSource identity is already bound to different metadata"
                )
            current_review_id = row["current_rights_review_id"]
            if current_review_id == review.review_id:
                self._assert_rights_review(review)
                return False
            if current_review_id is not None:
                raise RegistryError(
                    "KnowledgeSource already has another current rights review; "
                    "use record_rights_review with its expected review id"
                )
            self._insert_rights_review(review)
            updated = self.conn.execute(
                "UPDATE rag.knowledge_source SET current_rights_review_id = %s "
                "WHERE source_id = %s AND current_rights_review_id IS NULL",
                (review.review_id, source.source_id),
            )
            if updated.rowcount != 1:
                raise RegistryError(
                    "KnowledgeSource rights review changed concurrently"
                )
            return True

    def record_rights_review(
        self,
        source_id: str,
        review: RightsReviewRecord,
        *,
        expected_current_review_id: str | None,
    ) -> bool:
        """Append a rights decision with optimistic binding to the current review."""
        if review.source_id != source_id:
            raise RegistryError("rights review references a different KnowledgeSource")
        with self.conn.transaction():
            row = self.conn.execute(
                "SELECT current_rights_review_id FROM rag.knowledge_source "
                "WHERE source_id = %s FOR UPDATE",
                (source_id,),
            ).fetchone()
            if row is None:
                raise RegistryError("KnowledgeSource does not exist")
            current = row["current_rights_review_id"]
            if current == review.review_id:
                self._assert_rights_review(review)
                return False
            if current != expected_current_review_id:
                raise RegistryError("KnowledgeSource rights review is stale")
            self._insert_rights_review(review)
            updated = self.conn.execute(
                "UPDATE rag.knowledge_source SET current_rights_review_id = %s "
                "WHERE source_id = %s AND current_rights_review_id IS NOT DISTINCT FROM %s",
                (review.review_id, source_id, expected_current_review_id),
            )
            if updated.rowcount != 1:
                raise RegistryError(
                    "KnowledgeSource rights review changed concurrently"
                )
            return True

    def _insert_rights_review(self, review: RightsReviewRecord) -> None:
        try:
            self.conn.execute(
                "INSERT INTO rag.source_rights_review (review_id, source_id, status, "
                "license_identifier, terms_reference, evidence_reference, reviewed_by, reviewed_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (review_id) DO NOTHING",
                (
                    review.review_id,
                    review.source_id,
                    review.status,
                    review.license_identifier,
                    review.terms_reference,
                    review.evidence_reference,
                    review.reviewed_by,
                    review.reviewed_at,
                ),
            )
        except psycopg.Error as exc:
            raise _db_error(exc, "rights review insert") from None
        self._assert_rights_review(review)

    def _assert_rights_review(self, review: RightsReviewRecord) -> None:
        row = self.conn.execute(
            "SELECT source_id, status, license_identifier, terms_reference, evidence_reference, "
            "reviewed_by, reviewed_at FROM rag.source_rights_review WHERE review_id = %s",
            (review.review_id,),
        ).fetchone()
        if row is None or tuple(row.values()) != (
            review.source_id,
            review.status,
            review.license_identifier,
            review.terms_reference,
            review.evidence_reference,
            review.reviewed_by,
            review.reviewed_at,
        ):
            raise DuplicateRecordError(
                "rights review identity is already bound to different provenance"
            )

    def save_ingestion(
        self,
        document: DocumentRecord,
        version: DocumentVersionRecord,
        chunks: tuple[KnowledgeChunkRecord, ...],
    ) -> bool:
        """Persist one immutable version and its chunks; exact replays are idempotent."""
        if document.document_id != version.document_id:
            raise RegistryError("DocumentVersion references a different Document")
        if document.source_id != version.source_id:
            raise RegistryError(
                "DocumentVersion references a different KnowledgeSource"
            )
        if version.lifecycle is not DocumentLifecycle.DRAFT:
            raise RegistryError("new ingestion must start with a DRAFT DocumentVersion")
        if any(
            chunk.document_version_id != version.document_version_id
            or chunk.chunk_policy_version != version.chunk_policy_version
            for chunk in chunks
        ):
            raise RegistryError("chunk provenance does not match DocumentVersion")
        if not chunks:
            raise RegistryError("ingestion must contain at least one semantic chunk")

        with self.conn.transaction():
            self.conn.execute(
                "INSERT INTO rag.document (document_id, source_id, title) VALUES (%s, %s, %s) "
                "ON CONFLICT (document_id) DO NOTHING",
                (document.document_id, document.source_id, document.title),
            )
            logical = self.conn.execute(
                "SELECT source_id, title FROM rag.document WHERE document_id = %s",
                (document.document_id,),
            ).fetchone()
            if logical is None or tuple(logical.values()) != (
                document.source_id,
                document.title,
            ):
                raise DuplicateRecordError(
                    "Document identity is already bound to different metadata"
                )

            values = self._document_version_values(version)
            columns = tuple(values)
            try:
                self.conn.execute(
                    sql.SQL(
                        "INSERT INTO rag.document_version ({}) VALUES ({}) "
                        "ON CONFLICT DO NOTHING"
                    ).format(
                        sql.SQL(", ").join(
                            sql.Identifier(column) for column in columns
                        ),
                        sql.SQL(", ").join(sql.Placeholder() for _ in columns),
                    ),
                    tuple(values[column] for column in columns),
                )
            except psycopg.Error as exc:
                raise _db_error(exc, "DocumentVersion insert") from None
            existing = self.conn.execute(
                "SELECT * FROM rag.document_version WHERE document_version_id = %s "
                "OR (document_id = %s AND version = %s)",
                (version.document_version_id, version.document_id, version.version),
            ).fetchone()
            if existing is None:
                raise RegistryError("DocumentVersion could not be read after insertion")
            for column, value in values.items():
                if column in {"lifecycle", "lifecycle_event_seq"}:
                    continue
                if existing[column] != value:
                    raise DuplicateRecordError(
                        "DocumentVersion identity is already bound to different content or provenance"
                    )

            for chunk in chunks:
                self._insert_chunk(chunk)
        return True

    @staticmethod
    def _document_version_values(version: DocumentVersionRecord) -> dict[str, Any]:
        return {
            "document_version_id": version.document_version_id,
            "document_id": version.document_id,
            "version": version.version,
            "title": version.title,
            "source_id": version.source_id,
            "source_family": version.source_family,
            "source_origin": version.source_origin,
            "authority_class": version.authority_class,
            "rights_review_id": version.rights_review_id,
            "rights_status": version.rights_status,
            "license_identifier": version.license_identifier,
            "terms_reference": version.terms_reference,
            "rights_evidence_reference": version.rights_evidence_reference,
            "rights_reviewed_by": version.rights_reviewed_by,
            "rights_reviewed_at": version.rights_reviewed_at,
            "effective_from": version.effective_from,
            "effective_to": version.effective_to,
            "lifecycle": version.lifecycle.value,
            "lifecycle_event_seq": 0,
            "language": version.language,
            "content_sha256": version.content_sha256,
            "ingested_at": version.ingested_at,
            "raw_artifact_reference": version.raw_artifact_reference,
            "parser_version": version.parser_version,
            "normalizer_version": version.normalizer_version,
            "chunk_policy_version": version.chunk_policy_version,
        }

    def _insert_chunk(self, chunk: KnowledgeChunkRecord) -> None:
        values = (
            chunk.chunk_id,
            chunk.document_version_id,
            json.dumps(chunk.section_path, ensure_ascii=False),
            chunk.ordinal,
            chunk.identity_occurrence,
            chunk.content,
            chunk.content_sha256,
            chunk.source_location,
            chunk.chunk_policy_version,
        )
        try:
            self.conn.execute(
                "INSERT INTO rag.knowledge_chunk (chunk_id, document_version_id, section_path, "
                "ordinal, identity_occurrence, content, content_sha256, source_location, chunk_policy_version) "
                "VALUES (%s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                values,
            )
        except psycopg.Error as exc:
            raise _db_error(exc, "KnowledgeChunk insert") from None
        existing = self.conn.execute(
            "SELECT document_version_id, section_path, ordinal, identity_occurrence, content, "
            "content_sha256, source_location, chunk_policy_version FROM rag.knowledge_chunk "
            "WHERE chunk_id = %s OR (document_version_id = %s AND ordinal = %s)",
            (chunk.chunk_id, chunk.document_version_id, chunk.ordinal),
        ).fetchone()
        expected_path = list(chunk.section_path)
        if existing is None or tuple(existing.values()) != (
            chunk.document_version_id,
            expected_path,
            chunk.ordinal,
            chunk.identity_occurrence,
            chunk.content,
            chunk.content_sha256,
            chunk.source_location,
            chunk.chunk_policy_version,
        ):
            raise DuplicateRecordError(
                "KnowledgeChunk identity is already bound to different content or provenance"
            )

    def transition_document_version(
        self,
        document_version_id: str,
        *,
        expected_status: DocumentLifecycle,
        target_status: DocumentLifecycle,
        actor: str,
        evidence_reference: str,
    ) -> int:
        """Record an allowed lifecycle change with expected-state concurrency control."""
        try:
            with self.conn.transaction():
                row = self.conn.execute(
                    "SELECT rag.transition_document_version(%s, %s, %s, %s, %s) AS event_seq",
                    (
                        document_version_id,
                        expected_status.value,
                        target_status.value,
                        actor,
                        evidence_reference,
                    ),
                ).fetchone()
        except psycopg.Error as exc:
            raise _db_error(exc, "DocumentVersion lifecycle transition") from None
        if row is None or row["event_seq"] is None:
            raise StaleLifecycleError(
                f"DocumentVersion {document_version_id} is not {expected_status.value}"
            )
        return int(row["event_seq"])

    def get_document_version(self, document_version_id: str) -> dict[str, Any] | None:
        return self.conn.execute(
            "SELECT * FROM rag.document_version WHERE document_version_id = %s",
            (document_version_id,),
        ).fetchone()

    def list_chunks(self, document_version_id: str) -> list[dict[str, Any]]:
        return self.conn.execute(
            "SELECT chunk_id, document_version_id, section_path, ordinal, identity_occurrence, "
            "content, content_sha256, source_location, chunk_policy_version "
            "FROM rag.knowledge_chunk WHERE document_version_id = %s ORDER BY ordinal",
            (document_version_id,),
        ).fetchall()

    def list_lifecycle_events(self, document_version_id: str) -> list[dict[str, Any]]:
        return self.conn.execute(
            "SELECT document_version_id, event_seq, source_status, target_status, actor, "
            "evidence_reference, occurred_at FROM rag.document_lifecycle_event "
            "WHERE document_version_id = %s ORDER BY event_seq",
            (document_version_id,),
        ).fetchall()

    def create_corpus_version(
        self, corpus: CorpusVersionRecord, *, created_by: str
    ) -> bool:
        """Atomically store an exact eligible member set; exact replays are idempotent."""
        try:
            with self.conn.transaction():
                row = self.conn.execute(
                    "SELECT rag.create_corpus_version(%s, %s, %s, %s, %s::text[]) AS inserted",
                    (
                        corpus.corpus_version_id,
                        corpus.content_sha256,
                        corpus.created_at,
                        created_by,
                        list(corpus.document_version_ids),
                    ),
                ).fetchone()
        except psycopg.Error as exc:
            if isinstance(exc, errors.UniqueViolation):
                raise DuplicateRecordError(
                    "CorpusVersion identity is already bound to different membership"
                ) from None
            raise _db_error(exc, "CorpusVersion creation") from None
        if row is None:
            raise RegistryError("CorpusVersion function returned no result")
        return bool(row["inserted"])

    def corpus_members(self, corpus_version_id: str) -> tuple[str, ...] | None:
        exists = self.conn.execute(
            "SELECT 1 FROM rag.corpus_version WHERE corpus_version_id = %s",
            (corpus_version_id,),
        ).fetchone()
        if exists is None:
            return None
        rows = self.conn.execute(
            "SELECT document_version_id FROM rag.corpus_version_member "
            "WHERE corpus_version_id = %s ORDER BY document_version_id",
            (corpus_version_id,),
        ).fetchall()
        return tuple(row["document_version_id"] for row in rows)

    def iter_document_versions(self) -> Iterator[dict[str, Any]]:
        cursor = self.conn.execute(
            "SELECT document_version_id, document_id, version, lifecycle, rights_status, "
            "effective_from, effective_to, content_sha256, ingested_at "
            "FROM rag.document_version ORDER BY document_id, version"
        )
        yield from cursor
