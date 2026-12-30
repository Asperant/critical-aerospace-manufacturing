"""WP-DR-001 round trip against the REAL stack (TEST-DR-001-002; RESTORE-PG-001,
TEST-DATA-CHECKSUM).

Runs in t1-integration after `infra/compose/stack.sh up full`, with the
environment from `stack.sh env`: a real BackupSet of every platform database
(pg_dump under an exported snapshot) plus a real RC-B object from SeaweedFS,
checksum verification, and a restore drill into an isolated PostgreSQL container
whose row counts and schema versions must equal the snapshot. Missing
infrastructure fails, it never skips.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cap_backup as cb  # noqa: E402

pytestmark = pytest.mark.integration


def test_backup_verify_and_restore_drill_against_the_running_platform(
    tmp_path: Path,
) -> None:
    if not os.environ.get("CAP_S3_ENDPOINT") or shutil.which("docker") is None:
        pytest.fail(
            "needs the running platform: infra/compose/stack.sh up full and stack.sh env"
        )
    running = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.Running}}", cb.PG_CONTAINER],
        capture_output=True,
        text=True,
        check=False,
    )
    assert running.stdout.strip() == "true", f"{cb.PG_CONTAINER} is not running"

    from cap_artifacts import ArtifactStore, S3Client, StoreConfig

    admin = S3Client(StoreConfig.from_env(role="admin"))
    ArtifactStore(admin).ensure_buckets()
    admin.close()
    writer = S3Client(StoreConfig.from_env())
    key = f"v1/dr-001-test/{uuid.uuid4().hex}/blob"
    data = os.urandom(4096)
    writer.put_object(
        cb.RC_B_BUCKET,
        key,
        data,
        "application/octet-stream",
        hashlib.sha256(data).hexdigest(),
    )
    try:
        context = cb.deployment_context("integration", "REL-ci-integration", None)
        result = cb.create_backup_set(
            tmp_path / "sets", cb.DockerPostgres(), cb.S3Objects(os.environ), context
        )
        assert result.problems == []
        manifest = result.manifest
        databases = {d["database"] for d in manifest["db_backups"]}
        assert {"cap", "mlflow", "temporal"} <= databases
        backed_up = {o["key"]: o for o in manifest["object_backup"]["objects"]}
        assert backed_up[key]["sha256"] == hashlib.sha256(data).hexdigest()
        assert (result.path / backed_up[key]["file"]).read_bytes() == data

        verification = cb.verify_backup_set(result.path, cb.DockerPostgres())
        assert verification["result"] == "PASS", verification["problems"]
        with_tables = {d["database"] for d in manifest["db_backups"] if d["row_counts"]}
        assert with_tables >= {"cap", "mlflow", "temporal"}
        assert all(
            entries > 0
            for name, entries in verification["pg_restore_toc_entries"].items()
            if name in with_tables
        )

        drill = cb.drill_pg(
            result.path,
            "cap",
            cb.DockerScratch(),
            target_release="REL-ci-integration",
            environment_id="integration",
            out_dir=tmp_path / "drills",
        )
        assert drill["validation_result"] == "PASS", drill["checks"]
        assert cb.drill_problems(drill) == []
        leftover = subprocess.run(
            [
                "docker",
                "ps",
                "-a",
                "--filter",
                "name=cap-restore-drill-",
                "--format",
                "{{.Names}}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert leftover.stdout.strip() == "", "the drill container was not removed"

        # Corrupting one byte of a dump must fail verification (NFR-REC-006).
        dump = result.path / "postgres" / "cap.dump"
        raw = bytearray(dump.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        dump.write_bytes(bytes(raw))
        assert (
            cb.verify_backup_set(result.path, cb.DockerPostgres())["result"] == "FAIL"
        )
    finally:
        writer.delete_object(cb.RC_B_BUCKET, key)
        writer.close()
