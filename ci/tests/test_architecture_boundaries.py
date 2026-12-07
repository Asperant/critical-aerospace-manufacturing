from __future__ import annotations

import json
from pathlib import Path

from check_architecture_boundaries import check, check_registry, check_service_sources

ROOT = Path(__file__).resolve().parents[2]


def test_current_repository_passes_architecture_boundary_rules() -> None:
    assert check(ROOT) == []


def test_non_core_service_cannot_import_private_database_or_core_repository(
    tmp_path: Path,
) -> None:
    source = tmp_path / "services" / "operations-bff" / "src" / "bad.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "import psycopg\nfrom manufacturing_core.repository import Repository\n",
        encoding="utf-8",
    )
    errors = check_service_sources(tmp_path)
    assert any("private database import" in item for item in errors)
    assert any("direct private manufacturing-core import" in item for item in errors)


def test_service_source_cannot_embed_literal_credentials(tmp_path: Path) -> None:
    source = tmp_path / "services" / "example" / "src" / "config.py"
    source.parent.mkdir(parents=True)
    source.write_text('client_secret = "not-allowed"\n', encoding="utf-8")
    assert any("literal credential" in item for item in check_service_sources(tmp_path))


def test_typescript_service_cannot_import_private_database_or_embed_credentials(
    tmp_path: Path,
) -> None:
    source = tmp_path / "services" / "command-center-web" / "src" / "bad.ts"
    source.parent.mkdir(parents=True)
    source.write_text(
        'import { Pool } from "pg";\nconst config = { clientSecret: "not-allowed" };\n',
        encoding="utf-8",
    )
    errors = check_service_sources(tmp_path)
    assert any("private database import" in item for item in errors)
    assert any("literal credential" in item for item in errors)


def test_registry_requires_unique_registered_canonical_producers(
    tmp_path: Path,
) -> None:
    registry = tmp_path / "packages" / "contracts" / "registry"
    registry.mkdir(parents=True)
    (tmp_path / "packages" / "contracts" / "producer-authorities.json").write_text(
        json.dumps(
            {
                "producers": [
                    {
                        "producer": "core",
                        "source_roots": ["services/core/contracts/"],
                        "contracts": [
                            {"family": "core.example", "contract_type": "QUERY"}
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    declaration = {
        "contract_id": "core.example.v1",
        "canonical_producer": "unknown",
        "contract_type": "QUERY",
        "output_schema": {"path": "services/core/contracts/v1/core.example.json"},
    }
    (registry / "one.json").write_text(json.dumps(declaration), encoding="utf-8")
    (registry / "two.json").write_text(json.dumps(declaration), encoding="utf-8")
    errors = check_registry(tmp_path)
    assert any("not registered" in item for item in errors)
    assert any("duplicate contract_id" in item for item in errors)


def test_registered_producer_cannot_claim_another_producers_contract_family(
    tmp_path: Path,
) -> None:
    registry = tmp_path / "packages" / "contracts" / "registry"
    registry.mkdir(parents=True)
    (tmp_path / "packages" / "contracts" / "producer-authorities.json").write_text(
        json.dumps(
            {
                "producers": [
                    {
                        "producer": "manufacturing-core",
                        "source_roots": ["services/manufacturing-core/contracts/"],
                        "contracts": [
                            {"family": "core.order-query", "contract_type": "QUERY"}
                        ],
                    },
                    {
                        "producer": "scheduler-service",
                        "source_roots": ["services/scheduler-service/contracts/"],
                        "contracts": [
                            {
                                "family": "scheduler.recovery-plan",
                                "contract_type": "ARTIFACT",
                            }
                        ],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (registry / "misowned.json").write_text(
        json.dumps(
            {
                "contract_id": "core.order-query.v1",
                "canonical_producer": "scheduler-service",
                "contract_type": "QUERY",
                "output_schema": {
                    "path": "services/manufacturing-core/contracts/v1/order-query.schema.json"
                },
            }
        ),
        encoding="utf-8",
    )
    errors = check_registry(tmp_path)
    assert any("does not own family 'core.order-query'" in item for item in errors)


def test_contract_schema_must_reside_under_its_producers_source_root(
    tmp_path: Path,
) -> None:
    registry = tmp_path / "packages" / "contracts" / "registry"
    registry.mkdir(parents=True)
    (tmp_path / "packages" / "contracts" / "producer-authorities.json").write_text(
        json.dumps(
            {
                "producers": [
                    {
                        "producer": "manufacturing-core",
                        "source_roots": ["services/manufacturing-core/contracts/"],
                        "contracts": [
                            {"family": "core.order-query", "contract_type": "QUERY"}
                        ],
                    },
                    {
                        "producer": "scheduler-service",
                        "source_roots": ["services/scheduler-service/contracts/"],
                        "contracts": [
                            {
                                "family": "scheduler.recovery-plan",
                                "contract_type": "ARTIFACT",
                            }
                        ],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    (registry / "misowned-schema.json").write_text(
        json.dumps(
            {
                "contract_id": "core.order-query.v1",
                "canonical_producer": "manufacturing-core",
                "contract_type": "QUERY",
                "output_schema": {
                    "path": "services/scheduler-service/contracts/v1/order-query.schema.json"
                },
            }
        ),
        encoding="utf-8",
    )
    errors = check_registry(tmp_path)
    assert any(
        "output schema path is outside canonical producer" in item for item in errors
    )
