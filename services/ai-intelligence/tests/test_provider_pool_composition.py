from __future__ import annotations

from pathlib import Path

import pytest
from ai_intelligence.application import _rca_app_from_environment

ROOT = Path(__file__).resolve().parents[3]


def test_pool_composition_requires_explicit_free_tier_quota_limits(
    tmp_path: Path,
) -> None:
    credential = tmp_path / "gemini-api-key"
    credential.write_text("synthetic-test-credential\n", encoding="utf-8")
    credential.chmod(0o600)
    environment = {
        "CAP_AI_CORE_BASE_URL": "http://core:8081",
        "CAP_AI_SIMULATOR_BASE_URL": "http://sim:8085",
        "CAP_QDRANT_URL": "http://qdrant:6333",
        "CAP_QDRANT_READ_API_KEY": "synthetic-read-key",
        "CAP_RAG_RUNTIME_DSN": "postgresql://rag:synthetic@pg:5432/cap",
        "CAP_RAG_COLLECTION_NAME": "rag-coll",
        "CAP_RAG_CORPUS_VERSION_ID": "cv_1",
        "CAP_RAG_RETRIEVAL_PROFILE_ID": "rp_1",
        "CAP_AI_PROVIDER_KIND": "pool",
        "GROQ_API_KEY": "synthetic-groq-key",
        "CAP_AI_GEMINI_API_KEY_FILE": str(credential),
        "CAP_AI_QUOTA_STATE_FILE": str(tmp_path / "groq-quota.json"),
        "CAP_AI_GEMINI_QUOTA_STATE_FILE": str(tmp_path / "gemini-quota.json"),
        "CAP_AI_GEMINI_FREE_RPM": "10",
        "CAP_AI_GEMINI_FREE_TPM": "10000",
        "CAP_AI_GEMINI_FREE_RPD": "100",
    }

    with pytest.raises(ValueError, match="CAP_AI_GEMINI_FREE_TPD"):
        _rca_app_from_environment(
            environment,
            repo_root=ROOT,
            service_verifier=object(),  # type: ignore[arg-type]
            actor_verifier=object(),  # type: ignore[arg-type]
            store=object(),  # type: ignore[arg-type]
            registry=object(),
            run_grant_broker=object(),  # type: ignore[arg-type]
        )
