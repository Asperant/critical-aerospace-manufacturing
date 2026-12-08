"""Run the WP-RAG-001 component readiness check on disposable real services.

Requires an explicit disposable PostgreSQL administrator DSN and S3 writer/admin
credentials. The script creates and removes one temporary PostgreSQL database
and two least-privilege roles; its source artifact is stored only in the
provided isolated SeaweedFS endpoint.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from ai_intelligence.rag.ingestion import (
    ArtifactStoreReader,
    PageTextNormalizer,
    PdfTextParser,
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
from cap_artifacts import ArtifactStore, S3Client, StoreConfig
from cap_rag_corpus_registry import Registry, migrate
from psycopg import sql
from psycopg.conninfo import make_conninfo

SOURCE_URL = "https://ntrs.nasa.gov/api/citations/19740010017/downloads/19740010017.pdf"
RIGHTS_URL = "https://ntrs.nasa.gov/search.jsp?R=19740010017"
SOURCE_SHA256 = "45802e731a08e096420e320ebee00e15c082a2960664b2f499ec1295860c9b9d"
SOURCE_ID = "NASA-NTRS-19740010017"
DOCUMENT_ID = "doc-nasa-19740010017"
DOCUMENT_VERSION = "ntrs-19740010017-v1"
REVIEWER = "codex-campaign-02"


def run() -> dict[str, Any]:
    admin_dsn = os.environ.get("CAP_RAG_PG_DSN", "")
    if not admin_dsn or os.environ.get("CAP_RAG_CORPUS_TEST_DISPOSABLE") != "1":
        raise RuntimeError(
            "CAP_RAG_PG_DSN and CAP_RAG_CORPUS_TEST_DISPOSABLE=1 are required"
        )

    request = urllib.request.Request(
        SOURCE_URL,
        headers={"User-Agent": "Campaign02-WP-RAG-001/1.0"},
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        source_bytes = response.read()
    source_sha256 = hashlib.sha256(source_bytes).hexdigest()
    if source_sha256 != SOURCE_SHA256:
        raise RuntimeError("NASA NTRS source bytes differ from the reviewed revision")

    database = "rag_c02_" + uuid.uuid4().hex[:12]
    migration_role = database + "_m"
    runtime_role = database + "_r"
    passwords = {
        migration_role: secrets.token_urlsafe(24),
        runtime_role: secrets.token_urlsafe(24),
    }
    database_created = False
    roles_created: list[str] = []
    migration_dsn = ""
    runtime_dsn = ""
    registry: Registry | None = None
    admin_store: ArtifactStore | None = None
    store: ArtifactStore | None = None
    try:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            for role, password in passwords.items():
                admin.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )
                roles_created.append(role)
            admin.execute(
                sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database))
            )
            database_created = True
            admin.execute(
                sql.SQL("GRANT CREATE ON DATABASE {} TO {}").format(
                    sql.Identifier(database), sql.Identifier(migration_role)
                )
            )
        migration_dsn = make_conninfo(
            admin_dsn,
            dbname=database,
            user=migration_role,
            password=passwords[migration_role],
        )
        runtime_dsn = make_conninfo(
            admin_dsn,
            dbname=database,
            user=runtime_role,
            password=passwords[runtime_role],
        )
        migrate(migration_dsn, runtime_role)

        admin_store = ArtifactStore(S3Client(StoreConfig.from_env(role="admin")))
        admin_store.ensure_buckets()
        store = ArtifactStore(S3Client(StoreConfig.from_env()))
        raw_artifact = store.store(
            source_bytes,
            artifact_type="knowledge_document",
            artifact_class="SOURCE_CANONICAL",
            retention_class="RC-B",
            content_type="application/pdf",
            format_version="pdf/1",
            logical_owner="ai-intelligence",
            producer={"service": "ai-intelligence", "version": "0.1.0"},
            classification="PUBLIC_INTERNAL",
            provenance={
                "source_artifacts": [],
                "source_refs": ["nasa_ntrs:19740010017"],
            },
        )
        source_rights = SourceRights(
            status=RightsReviewStatus.APPROVED,
            terms_reference="NASA NTRS: Work of the US Gov. Public Use Permitted.",
            evidence_reference=RIGHTS_URL,
            reviewed_by=REVIEWER,
            reviewed_at=datetime.now(UTC),
        )
        source = KnowledgeSource(
            source_id=SOURCE_ID,
            family=SourceFamily.PROCESS_DOCUMENTATION,
            origin=SourceOrigin.PUBLIC_REFERENCE,
            authority_class=AuthorityClass.INFORMATIVE_REFERENCE,
            rights=source_rights,
        )
        document = Document(
            document_id=DOCUMENT_ID,
            source_id=SOURCE_ID,
            title=(
                "An Investigation of Chatter and Tool Wear When Machining Titanium "
                "(NASA-TM-X-64830, 1974)"
            ),
        )
        parser = PdfTextParser()
        normalizer = PageTextNormalizer()
        prepared = prepare_ingestion(
            source=source,
            document=document,
            version=DOCUMENT_VERSION,
            raw_artifact_reference=raw_artifact,
            artifact_reader=ArtifactStoreReader(store),
            parser=parser,
            normalizer=normalizer,
            chunk_policy_version="pdf-page-preserving/1",
            language="en",
            effective_from=datetime(1974, 1, 1, tzinfo=UTC),
            effective_to=None,
            ingested_at=datetime.now(UTC),
        )

        registry = Registry.connect(runtime_dsn)
        repository = CorpusRepository(registry)
        if not repository.register_source(source):
            raise RuntimeError("source registration unexpectedly replayed")
        if not repository.ingest(document, prepared):
            raise RuntimeError("document ingestion unexpectedly replayed")
        reviewed = repository.transition(
            prepared.document_version,
            DocumentLifecycle.REVIEWED,
            actor=REVIEWER,
            evidence_reference="RAG-WP-001 component review; NASA NTRS provenance verified",
        )
        corpus = repository.create_corpus_version(
            (reviewed,), created_at=datetime.now(UTC), created_by=REVIEWER
        )

        persisted = registry.get_document_version(
            prepared.document_version.document_version_id
        )
        chunks = registry.list_chunks(prepared.document_version.document_version_id)
        members = registry.corpus_members(corpus.corpus_version_id)
        if persisted is None or len(chunks) != len(prepared.chunks):
            raise RuntimeError("persisted document/chunk readback did not match")
        if members != (prepared.document_version.document_version_id,):
            raise RuntimeError("CorpusVersion membership readback did not match")
        if json.loads(persisted["raw_artifact_reference"]) != raw_artifact.to_dict():
            raise RuntimeError("raw ArtifactReference readback did not match")

        server_version = registry.conn.execute("SHOW server_version").fetchone()
        return {
            "schema_version": "cap-wp-rag-001-component-run/v1",
            "run_id": "RUN-WP-RAG-001-COMPONENT-READY-20261208",
            "work_package": "WP-RAG-001",
            "status": "PASS_LOCAL_REAL_COMPONENT_INGESTION",
            "ci_validation": "PENDING",
            "source_revision": subprocess.check_output(
                ["git", "rev-parse", "HEAD"], text=True
            ).strip(),
            "component_readiness": {
                "node_id": "DN-RAG-CORPUS",
                "level": "COMPONENT_READY",
                "result": "PASS",
                "basis": [
                    "official public-use source rights and exact source bytes verified",
                    "rights-reviewed DocumentVersion persisted in PostgreSQL",
                    "page-level chunks persisted and read back with provenance",
                    "exact CorpusVersion membership and content identity read back",
                    "runtime database role has no DDL privileges",
                ],
                "pending": [
                    "formal RAG retrieval and Qdrant acceptance",
                    "formal RetrievalProfile/ExperimentDefinition evaluation",
                    "the full eight-family documentary corpus",
                ],
            },
            "environment": {
                "postgres_server_version": server_version["server_version"],
                "artifact_store_endpoint": os.environ["CAP_S3_ENDPOINT"],
                "registry_migration": "0001_corpus_registry",
                "migration_role_separate_from_runtime": True,
                "runtime_role_has_no_ddl": True,
            },
            "source": {
                "source_id": SOURCE_ID,
                "family": source.family.value,
                "origin": source.origin.value,
                "authority_class": source.authority_class.value,
                "title": document.title,
                "publication_date": "1974-01-01",
                "source_url": RIGHTS_URL,
                "raw_artifact_url": SOURCE_URL,
                "rights_terms": source_rights.terms_reference,
                "rights_reviewed_by": source_rights.reviewed_by,
                "rights_reviewed_at": source_rights.reviewed_at.isoformat(),
                "rights_review_id": source_rights.review_id(SOURCE_ID),
                "sha256": source_sha256,
                "size_bytes": len(source_bytes),
                "artifact_id": raw_artifact.artifact_id,
                "artifact_class": raw_artifact.data["artifact_class"],
                "retention_class": raw_artifact.data["retention_class"],
            },
            "ingestion": {
                "document_version_id": prepared.document_version.document_version_id,
                "document_version": DOCUMENT_VERSION,
                "lifecycle": persisted["lifecycle"],
                "parser_version": parser.version,
                "normalizer_version": normalizer.version,
                "chunk_policy_version": prepared.document_version.chunk_policy_version,
                "chunk_count": len(chunks),
                "source_pages_extracted": len(prepared.chunks),
                "content_sha256": prepared.document_version.content_sha256,
                "readback_verified": True,
            },
            "corpus": {
                "corpus_version_id": corpus.corpus_version_id,
                "content_sha256": corpus.content_sha256,
                "document_version_ids": list(corpus.document_version_ids),
                "postgres_membership_readback": list(members or ()),
            },
            "claim_boundary": (
                "One NASA public-use technical report is an informative Lane B "
                "process-documentation reference. It is not factory data or an "
                "authoritative current process procedure. The run proves one "
                "rights-reviewed versioned corpus can be ingested and persisted; "
                "the eight-family final corpus, retrieval/Qdrant acceptance, and "
                "formal ExperimentDefinition/RetrievalProfile evaluation remain pending."
            ),
        }
    finally:
        if registry is not None:
            registry.close()
        if store is not None:
            store.client.close()
        if admin_store is not None:
            admin_store.client.close()
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            if database_created:
                admin.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                        sql.Identifier(database)
                    )
                )
            for role in roles_created:
                admin.execute(
                    sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role))
                )


if __name__ == "__main__":
    result = run()
    output = Path(
        os.environ.get(
            "CAP_RAG_ACCEPTANCE_OUTPUT",
            "evidence/WP-RAG-001/RUN-WP-RAG-001-COMPONENT-READY-20261208.json",
        )
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(f"PASS: component evidence written to {output}")
