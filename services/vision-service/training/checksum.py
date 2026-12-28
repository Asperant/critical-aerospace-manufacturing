"""TEST-DATA-CHECKSUM for Vision ModelPackages (WP-VDATA-004).

    checksum.py <repo> <local store dir> <out.json>

Recomputes the sha256 and byte count of every committed package's ONNX from the
store its manifest declares: the MLflow run artifact ``onnx/model.onnx`` for
packages bound to a training run, otherwise the training host's local artifact
store (content-addressed: any file under the directory with that digest). A
one-byte change of each artifact must be detected. Exit status 1 on any mismatch
or missing artifact; nothing is skipped silently.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _mlflow_bytes(run_id: str) -> bytes:
    from mlflow.tracking import MlflowClient

    with tempfile.TemporaryDirectory() as tmp:
        path = MlflowClient().download_artifacts(run_id, "onnx/model.onnx", tmp)
        return Path(path).read_bytes()


def main() -> int:
    repo, store, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    local: dict[str, Path] = {}
    for path in sorted(store.rglob("*.onnx")):
        local.setdefault(_digest(path.read_bytes()), path)
    rows: list[dict[str, Any]] = []
    for manifest in sorted(
        (repo / "services/vision-service/model-packages").glob("*/*/package.json")
    ):
        package = json.loads(manifest.read_text())
        artifact = package.get("artifact")
        key = f"{package['package_id']}@{package['version']}"
        if not isinstance(artifact, dict):
            rows.append(
                {
                    "package": key,
                    "result": "NO_ARTIFACT",
                    "note": "parameter-only package",
                }
            )
            continue
        run = (package.get("training_run") or {}).get("run_id")
        if run:
            source, data = f"mlflow:{run}/onnx/model.onnx", _mlflow_bytes(run)
        elif artifact["sha256"] in local:
            path = local[artifact["sha256"]]
            source, data = f"local:{path.relative_to(store)}", path.read_bytes()
        else:
            rows.append(
                {
                    "package": key,
                    "result": "MISSING",
                    "declared_sha256": artifact["sha256"],
                }
            )
            continue
        tampered = bytearray(data)
        tampered[len(tampered) // 2] ^= 0x01
        rows.append(
            {
                "package": key,
                "source": source,
                "declared_sha256": artifact["sha256"],
                "observed_sha256": _digest(data),
                "declared_bytes": artifact.get("bytes"),
                "observed_bytes": len(data),
                "one_byte_change_detected": _digest(bytes(tampered))
                != artifact["sha256"],
                "result": "PASS"
                if _digest(data) == artifact["sha256"]
                and len(data) == artifact.get("bytes")
                and _digest(bytes(tampered)) != artifact["sha256"]
                else "FAIL",
            }
        )
    failed = [r["package"] for r in rows if r["result"] in {"FAIL", "MISSING"}]
    report = {
        "schema": "vision.package-checksum/v1",
        "verification": "TEST-DATA-CHECKSUM",
        "environment": "EVALUATION (training host)",
        "tracking_uri": os.environ.get("MLFLOW_TRACKING_URI"),
        "packages": rows,
        "verdict": "FAIL" if failed else "PASS",
        "failures": failed,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1) + "\n")
    print(report["verdict"], len(rows), "packages", failed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
