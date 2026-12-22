#!/usr/bin/python3 -I
"""Scheduled Plane backup with isolated restore verification and bounded retention (CHG-129)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


def _load_plane_backup() -> Any:
    if "plane_backup" in sys.modules:
        return sys.modules["plane_backup"]
    try:
        import plane_backup as loaded

        return loaded
    except ModuleNotFoundError:
        sibling = Path(__file__).resolve().parent / "plane_backup.py"
        spec = importlib.util.spec_from_file_location("plane_backup", sibling)
        if spec is None or spec.loader is None:
            raise
        loaded = importlib.util.module_from_spec(spec)
        sys.modules["plane_backup"] = loaded
        spec.loader.exec_module(loaded)
        return loaded


plane_backup = _load_plane_backup()

BACKUP_DIR_RE = re.compile(r"^plane-\d{8}T\d{6}Z-[0-9a-f]{8}$")
VERIFY_CONTAINER_RE = re.compile(r"^plane-restore-verify-[0-9a-f]{32}$")
DEFAULT_KEEP = 7


def _load_manifest_created(path: Path) -> str:
    return path.name


def prune_old_backups(
    backup_root: Path = plane_backup.BACKUP_ROOT,
    *,
    keep: int = DEFAULT_KEEP,
    protected: Path | None = None,
) -> list[str]:
    """Remove only verified timestamped plane-* directories older than `keep`."""
    if keep < 1:
        raise ValueError("keep must be >= 1")
    if backup_root.is_symlink() or not backup_root.is_dir():
        return []
    candidates = [
        p
        for p in backup_root.iterdir()
        if not p.is_symlink() and p.is_dir() and BACKUP_DIR_RE.fullmatch(p.name)
    ]
    candidates.sort(key=lambda p: p.name, reverse=True)
    removed: list[str] = []
    for old in candidates[keep:]:
        if protected is not None and old.resolve() == protected.resolve():
            continue
        shutil.rmtree(old)
        removed.append(str(old))
    return removed


def cleanup_verify_container(container_name: str) -> bool:
    """Remove only an ephemeral plane-restore-verify-* container created by this run."""
    if not VERIFY_CONTAINER_RE.fullmatch(container_name):
        raise ValueError(
            f"Refusing to remove non-ephemeral container: {container_name}"
        )
    proc = subprocess.run(
        ["docker", "rm", "-f", container_name],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def run_scheduled_backup(*, keep: int = DEFAULT_KEEP) -> dict[str, Any]:
    b_res = plane_backup.backup()
    if b_res.get("result") != "PASS":
        raise RuntimeError("Plane backup did not return PASS")
    b_path = Path(str(b_res["backup_path"]))
    v_res = plane_backup.verify_restore(b_path)
    if v_res.get("result") != "PASS":
        raise RuntimeError("Isolated restore verification did not return PASS")
    container = str(v_res.get("container", ""))
    cleaned_container = False
    if container:
        cleaned_container = cleanup_verify_container(container)
    pruned = prune_old_backups(plane_backup.BACKUP_ROOT, keep=keep, protected=b_path)
    return {
        "result": "PASS",
        "backup": b_res,
        "isolated_restore": v_res,
        "ephemeral_container_removed": cleaned_container,
        "pruned_backups": pruned,
        "keep": keep,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", type=int, default=DEFAULT_KEEP)
    args = parser.parse_args(argv)
    if args.keep < 1:
        parser.error("--keep must be >= 1")
    out = run_scheduled_backup(keep=args.keep)
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
