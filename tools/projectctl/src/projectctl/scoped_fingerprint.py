"""Deterministic scoped evidence fingerprinting (CHG-110 / F-006).

Computes content-addressed digests over a WP's relevant dependency closure
so unrelated documentation or other-WP changes do not invalidate valid evidence,
while relevant source, contract, test, or CI changes do invalidate it.
Uncertain coverage fails closed.
"""

import json
from hashlib import sha256
from pathlib import Path
from typing import Any

FINGERPRINT_SCHEMA = "cap.scoped-fingerprint/v1"


def compute_scoped_fingerprint(
    root: Path,
    *,
    wp_id: str,
    relevant_paths: list[str],
    dependency_closure: list[str] | None = None,
    required_ci_config: list[str] | None = None,
    toolchain_versions: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Return a deterministic SHA-256 fingerprint or fail closed on missing paths."""
    if not relevant_paths:
        return {
            "schema": FINGERPRINT_SCHEMA,
            "wp_id": wp_id,
            "valid": False,
            "invalidation_reason": "UNCERTAIN_DEPENDENCY_COVERAGE",
            "digest": None,
            "files": {},
        }
    all_paths = sorted(
        set(relevant_paths)
        | set(dependency_closure or [])
        | set(required_ci_config or ["ci/required_checks.json"])
    )
    file_hashes: dict[str, str] = {}
    missing: list[str] = []
    for rel in all_paths:
        if rel.startswith("/") or ".." in Path(rel).parts:
            missing.append(rel)
            continue
        target = root / rel
        if not target.is_file():
            missing.append(rel)
            continue
        file_hashes[rel] = sha256(target.read_bytes()).hexdigest()
    if missing:
        return {
            "schema": FINGERPRINT_SCHEMA,
            "wp_id": wp_id,
            "valid": False,
            "invalidation_reason": f"MISSING_SCOPED_INPUTS:{','.join(missing[:5])}",
            "digest": None,
            "files": file_hashes,
        }
    payload = {
        "schema": FINGERPRINT_SCHEMA,
        "wp_id": wp_id,
        "files": file_hashes,
        "toolchain_versions": dict(sorted((toolchain_versions or {}).items())),
    }
    digest = sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return {
        "schema": FINGERPRINT_SCHEMA,
        "wp_id": wp_id,
        "valid": True,
        "invalidation_reason": None,
        "digest": digest,
        "files": file_hashes,
    }
