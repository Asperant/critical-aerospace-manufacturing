"""Safety boundaries for the standalone operations script; no live Docker calls."""

import importlib.util
import json
from pathlib import Path

import pytest


def _load_ops_module(name: str, filename: str):
    path = Path(__file__).resolve().parents[2] / "operations" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def backup_module():
    return _load_ops_module("plane_backup", "plane_backup.py")


def test_restore_target_has_no_network_or_live_volume(backup_module):
    args = backup_module.restore_command("plane-restore-verify-test")
    assert args[args.index("--network") + 1] == "none"
    assert "--tmpfs" in args
    assert not set(args) & {
        "-v",
        "--volume",
        "--mount",
        "--volumes-from",
        "-p",
        "--publish",
    }
    assert backup_module.DB not in args


def test_checksums_detect_corruption_and_unexpected_files(
    backup_module, tmp_path, monkeypatch
):
    monkeypatch.setattr(backup_module, "BACKUP_ROOT", tmp_path)
    path = tmp_path / "backup"
    path.mkdir()
    file = path / "postgres.dump"
    file.write_bytes(b"snapshot")
    (path / "manifest.json").write_text(
        json.dumps({"sha256": {"postgres.dump": backup_module.digest(file)}})
    )
    assert backup_module.verify_files(path)["sha256"]
    file.write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        backup_module.verify_files(path)
    file.write_bytes(b"snapshot")
    (path / "unexpected").write_bytes(b"extra")
    with pytest.raises(ValueError, match="checksum"):
        backup_module.verify_files(path)


def test_backup_path_rejects_outside_root_and_symlink(
    backup_module, tmp_path, monkeypatch
):
    root = tmp_path / "backups"
    root.mkdir()
    monkeypatch.setattr(backup_module, "BACKUP_ROOT", root)
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(ValueError):
        backup_module.safe_backup(outside)
    link = root / "linked"
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        backup_module.safe_backup(link)


def test_sql_and_secret_expansion_are_not_interpolated_on_host(backup_module):
    args = backup_module.db_command("psql", ("-Atc", backup_module.COUNTS))
    assert args[-1] == backup_module.COUNTS
    assert '"$@"' in args[5]
    assert "$POSTGRES_PASSWORD" in args[5]


@pytest.fixture
def schedule_module(backup_module, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "plane_backup", backup_module)
    return _load_ops_module("plane_backup_schedule", "plane_backup_schedule.py")


def test_prune_old_backups_preserves_non_plane_dirs_and_newest(
    schedule_module, backup_module, tmp_path, monkeypatch
):
    monkeypatch.setattr(backup_module, "BACKUP_ROOT", tmp_path)
    preserved = tmp_path / "nvme-migration-20261221"
    preserved.mkdir()
    b1 = tmp_path / "plane-20261012T001216Z-e20cfede"
    b2 = tmp_path / "plane-20261221T041500Z-1111aaaa"
    b3 = tmp_path / "plane-20261222T041500Z-2222bbbb"
    for p in (b1, b2, b3):
        p.mkdir()
    removed = schedule_module.prune_old_backups(tmp_path, keep=2, protected=b3)
    assert removed == [str(b1)]
    assert preserved.is_dir()
    assert b2.is_dir() and b3.is_dir()
    assert not b1.exists()


def test_cleanup_verify_container_rejects_live_names(schedule_module):
    with pytest.raises(ValueError, match="non-ephemeral"):
        schedule_module.cleanup_verify_container("plane-app-plane-db-1")


def test_scheduled_backup_only_prunes_after_isolated_restore_pass(
    schedule_module, backup_module, tmp_path, monkeypatch
):
    b1 = tmp_path / "plane-20261012T001216Z-e20cfede"
    b2 = tmp_path / "plane-20261222T041500Z-2222bbbb"
    b1.mkdir()
    b2.mkdir()
    monkeypatch.setattr(backup_module, "BACKUP_ROOT", tmp_path)
    monkeypatch.setattr(
        backup_module,
        "backup",
        lambda: {"result": "PASS", "backup_path": str(b2)},
    )
    monkeypatch.setattr(
        backup_module,
        "verify_restore",
        lambda _p: {"result": "FAIL"},
    )
    with pytest.raises(RuntimeError, match="Isolated restore verification"):
        schedule_module.run_scheduled_backup(keep=1)
    assert b1.is_dir()


def test_schedule_script_imports_under_python_isolated_mode():
    import subprocess
    import sys

    schedule_path = (
        Path(__file__).resolve().parents[2] / "operations" / "plane_backup_schedule.py"
    )
    proc = subprocess.run(
        [sys.executable, "-I", str(schedule_path), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--keep" in proc.stdout
