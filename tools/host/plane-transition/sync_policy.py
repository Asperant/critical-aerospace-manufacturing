#!/usr/bin/python3
"""Durable policy synchronization (CHG-106 / F-002).

Separates unprivileged candidate staging/validation from privileged atomic
activation, preserving the last known valid installation and reporting policy
freshness without touching developer worktrees.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_REF_REPO = Path("/srv/ailab/project")
DEFAULT_STAGING_POLICY = Path(
    "/srv/ailab/remote-ssh/staging/plane-transition-policy.json"
)
DEFAULT_POLICY_DEST = Path("/etc/cap-plane-queue/transition-policy.json")
DEFAULT_CATALOG_DEST = Path("/etc/cap-plane-queue/catalog.json")
DEFAULT_STATE_DIR = Path("/var/lib/cap-plane-sync")
DEFAULT_PROJECTCTL_SRC = Path("/usr/local/libexec/cap-projectctl-src")


def _atomic_write(dest: Path, data: bytes, mode: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", dir=dest.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, dest)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise


def validate_candidate_policy(policy: dict[str, Any], ref_repo: Path) -> list[str]:
    """Validate candidate policy integrity and source bindings before activation."""
    errors: list[str] = []
    if not isinstance(policy, dict):
        return ["POLICY_NOT_OBJECT"]
    expected_digest = policy.get("policy_digest")
    if not isinstance(expected_digest, str) or len(expected_digest) != 64:
        errors.append("MISSING_POLICY_DIGEST")
    else:
        payload = dict(policy)
        payload.pop("policy_digest", None)
        actual_digest = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        if actual_digest != expected_digest:
            errors.append("POLICY_DIGEST_MISMATCH")
    manifest = policy.get("source_manifest")
    if not isinstance(manifest, dict) or not manifest:
        errors.append("MISSING_SOURCE_MANIFEST")
    else:
        for rel, expected_sha in manifest.items():
            if (
                not isinstance(rel, str)
                or rel.startswith("/")
                or ".." in rel.split("/")
            ):
                errors.append(f"INVALID_SOURCE_PATH:{rel}")
                continue
            target = ref_repo / rel
            if not target.is_file():
                errors.append(f"MISSING_SOURCE_FILE:{rel}")
                continue
            actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
            if actual_sha != expected_sha:
                errors.append(f"STALE_SOURCE_FILE:{rel}")
    contexts = policy.get("contexts")
    if not isinstance(contexts, dict) or not contexts:
        errors.append("MISSING_CONTEXTS")
    return errors


def check_repo_integrity(ref_repo: Path) -> dict[str, Any]:
    """Read-only check of reference repository cleanliness and origin/main alignment."""
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    base = [
        "git",
        "--no-optional-locks",
        "-c",
        f"safe.directory={ref_repo}",
        "-C",
        str(ref_repo),
    ]
    status = subprocess.check_output(
        [*base, "status", "--porcelain"], text=True, env=env
    ).strip()
    head = subprocess.check_output(
        [*base, "rev-parse", "HEAD"], text=True, env=env
    ).strip()
    remote = subprocess.check_output(
        [*base, "rev-parse", "origin/main"], text=True, env=env
    ).strip()
    return {
        "clean": status == "",
        "head": head,
        "origin_main": remote,
        "in_sync": head == remote and status == "",
    }


POLICY_RELEVANT_PREFIXES = (
    "docs/03_",
    "docs/04_",
    "docs/05_",
    "docs/07_",
    "docs/08_",
    "docs/09_",
    "project_control/",
    "tools/host/plane-transition/",
    "tools/projectctl/src/projectctl/",
)


def verify_trusted_tree(path: Path, allowed_uids: tuple[int, ...] = (0,)) -> list[str]:
    """Verify path and every parent directory up to / are owned by trusted UIDs and not world-writable."""
    import stat

    errors: list[str] = []
    cur = path.resolve()
    while True:
        try:
            st = cur.stat()
            if st.st_uid not in allowed_uids:
                errors.append(f"UNTRUSTED_OWNER:{cur}:uid={st.st_uid}")
            if st.st_mode & stat.S_IWOTH:
                errors.append(f"WORLD_WRITABLE:{cur}")
        except OSError as exc:
            errors.append(f"STAT_ERROR:{cur}:{exc}")
            break
        if cur == cur.parent:
            break
        cur = cur.parent
    return errors


def policy_inputs_changed(ref_repo: Path, from_sha: str, to_sha: str) -> bool:
    """Return True if any policy-relevant path changed between from_sha and to_sha."""
    if not from_sha or from_sha == to_sha:
        return False
    res = subprocess.run(
        [
            "git",
            "-c",
            f"safe.directory={ref_repo}",
            "-C",
            str(ref_repo),
            "diff",
            "--name-only",
            f"{from_sha}..{to_sha}",
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if res.returncode != 0:
        return True
    for line in res.stdout.splitlines():
        if line.startswith(POLICY_RELEVANT_PREFIXES):
            return True
    return False


def activate_policy(
    staged_path: Path,
    ref_repo: Path,
    policy_dest: Path = DEFAULT_POLICY_DEST,
    catalog_dest: Path = DEFAULT_CATALOG_DEST,
    state_dir: Path = DEFAULT_STATE_DIR,
) -> dict[str, Any]:
    """Verify staged policy and atomically activate it, preserving last-known-good."""
    raw = staged_path.read_bytes()
    policy = json.loads(raw.decode("utf-8"))
    errors = validate_candidate_policy(policy, ref_repo)
    if errors:
        raise ValueError("CANDIDATE_POLICY_INVALID:" + ",".join(errors[:5]))
    last_good = state_dir / "last-good"
    last_good.mkdir(parents=True, exist_ok=True)
    if policy_dest.is_file():
        _atomic_write(
            last_good / "transition-policy.json", policy_dest.read_bytes(), 0o600
        )
    if catalog_dest.is_file():
        _atomic_write(last_good / "catalog.json", catalog_dest.read_bytes(), 0o600)

    catalog = {
        "owners": {
            wp: ctx["work_package"]["primary_owner"]["canonical_name"]
            for wp, ctx in policy["contexts"].items()
        },
        "source_manifest": policy["source_manifest"],
    }
    _atomic_write(policy_dest, raw, 0o600)
    _atomic_write(
        catalog_dest,
        json.dumps(catalog, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        0o600,
    )
    status = {
        "status": "FRESH",
        "policy_digest": policy["policy_digest"],
        "synced_at": dt.datetime.now(dt.UTC).isoformat(),
        "work_packages": len(policy["contexts"]),
    }
    _atomic_write(
        state_dir / "status.json",
        json.dumps(status, sort_keys=True).encode("utf-8"),
        0o600,
    )
    return status


def rollback_policy(
    policy_dest: Path = DEFAULT_POLICY_DEST,
    catalog_dest: Path = DEFAULT_CATALOG_DEST,
    state_dir: Path = DEFAULT_STATE_DIR,
) -> dict[str, Any]:
    """Restore last known valid policy installation."""
    last_good = state_dir / "last-good"
    bak_policy = last_good / "transition-policy.json"
    bak_catalog = last_good / "catalog.json"
    if not bak_policy.is_file() or not bak_catalog.is_file():
        raise FileNotFoundError("LAST_KNOWN_GOOD_UNAVAILABLE")
    _atomic_write(policy_dest, bak_policy.read_bytes(), 0o600)
    _atomic_write(catalog_dest, bak_catalog.read_bytes(), 0o600)
    status = {
        "status": "ROLLED_BACK",
        "synced_at": dt.datetime.now(dt.UTC).isoformat(),
    }
    _atomic_write(
        state_dir / "status.json",
        json.dumps(status, sort_keys=True).encode("utf-8"),
        0o600,
    )
    return status


def sync_projectctl_bundle(
    ref_repo: Path,
    dest_src: Path = DEFAULT_PROJECTCTL_SRC,
) -> bool:
    """Atomically sync world-readable projectctl source from canonical ref_repo."""
    import shutil

    src_pkg = ref_repo / "tools/projectctl/src/projectctl"
    if not src_pkg.is_dir():
        return False
    dest_src.mkdir(parents=True, exist_ok=True)
    os.chmod(dest_src, 0o755)
    stage_dir = dest_src / ".stage-projectctl"
    target_pkg = dest_src / "projectctl"
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    shutil.copytree(src_pkg, stage_dir)
    for root_dir, dirs, files in os.walk(stage_dir):
        os.chmod(root_dir, 0o755)
        for d in dirs:
            os.chmod(Path(root_dir) / d, 0o755)
        for f in files:
            os.chmod(Path(root_dir) / f, 0o644)
    old_dir = dest_src / ".old-projectctl"
    if old_dir.exists():
        shutil.rmtree(old_dir)
    if target_pkg.exists():
        target_pkg.rename(old_dir)
    stage_dir.rename(target_pkg)
    if old_dir.exists():
        shutil.rmtree(old_dir)
    return True


def freshness_report(
    policy_dest: Path = DEFAULT_POLICY_DEST,
    ref_repo: Path = DEFAULT_REF_REPO,
    state_dir: Path = DEFAULT_STATE_DIR,
) -> dict[str, Any]:
    """Report current policy freshness against reference repo without mutating."""
    if not policy_dest.is_file():
        return {"fresh": False, "reason": "INSTALLED_POLICY_MISSING"}
    policy = json.loads(policy_dest.read_text(encoding="utf-8"))
    errors = validate_candidate_policy(policy, ref_repo)
    status_file = state_dir / "status.json"
    last_status = (
        json.loads(status_file.read_text(encoding="utf-8"))
        if status_file.is_file()
        else {}
    )
    return {
        "fresh": len(errors) == 0,
        "errors": errors,
        "policy_digest": policy.get("policy_digest"),
        "last_sync": last_status,
    }


def sync_from_canonical(
    ref_repo: Path = DEFAULT_REF_REPO,
    policy_dest: Path = DEFAULT_POLICY_DEST,
    catalog_dest: Path = DEFAULT_CATALOG_DEST,
    state_dir: Path = DEFAULT_STATE_DIR,
    staged_path: Path = DEFAULT_STAGING_POLICY,
) -> dict[str, Any]:
    """Fetch origin/main, rebuild & atomically activate only when policy inputs changed."""
    import fcntl
    import pwd
    import time

    ailab_uid = pwd.getpwnam("ailab").pw_uid
    errs = verify_trusted_tree(ref_repo, allowed_uids=(0, ailab_uid))
    if errs:
        raise PermissionError("UNTRUSTED_REF_REPO:" + ",".join(errs[:3]))
    venv_py = ref_repo / "ci/.venv/bin/python"
    if not venv_py.is_file():
        raise FileNotFoundError(f"TRUSTED_VENV_MISSING:{venv_py}")
    verrs = verify_trusted_tree(venv_py, allowed_uids=(0, ailab_uid))
    if verrs:
        raise PermissionError("UNTRUSTED_VENV:" + ",".join(verrs[:3]))

    lock_fd = os.open(
        "/run/cap-policy-sync.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
    )
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        for attempt in range(3):
            res = subprocess.run(
                [
                    "git",
                    "-c",
                    f"safe.directory={ref_repo}",
                    "-C",
                    str(ref_repo),
                    "fetch",
                    "origin",
                    "main",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if res.returncode == 0:
                break
            if attempt == 2:
                raise RuntimeError(f"GIT_FETCH_FAILED:{res.stderr.strip()[:80]}")
            time.sleep(1.0)
        head = subprocess.run(
            [
                "git",
                "-c",
                f"safe.directory={ref_repo}",
                "-C",
                str(ref_repo),
                "rev-parse",
                "HEAD",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        remote = subprocess.run(
            [
                "git",
                "-c",
                f"safe.directory={ref_repo}",
                "-C",
                str(ref_repo),
                "rev-parse",
                "origin/main",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        if head != remote and not policy_inputs_changed(ref_repo, head, remote):
            subprocess.run(
                [
                    "git",
                    "-c",
                    f"safe.directory={ref_repo}",
                    "-C",
                    str(ref_repo),
                    "merge",
                    "--ff-only",
                    "origin/main",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=20,
            )
            if DEFAULT_PROJECTCTL_SRC.parent.exists() and os.geteuid() == 0:
                sync_projectctl_bundle(ref_repo)
            rep = freshness_report(policy_dest, ref_repo, state_dir)
            if rep.get("fresh"):
                return {
                    "status": "NO_POLICY_INPUT_CHANGE",
                    "ref_sha": remote,
                    "fresh": True,
                }
        if head != remote:
            subprocess.run(
                [
                    "git",
                    "-c",
                    f"safe.directory={ref_repo}",
                    "-C",
                    str(ref_repo),
                    "merge",
                    "--ff-only",
                    "origin/main",
                ],
                capture_output=True,
                text=True,
                check=True,
                timeout=20,
            )
        rep_before = freshness_report(policy_dest, ref_repo, state_dir)
        if rep_before.get("fresh") and head == remote:
            return {"status": "ALREADY_FRESH", "ref_sha": head, "fresh": True}
        if DEFAULT_PROJECTCTL_SRC.parent.exists() and os.geteuid() == 0:
            sync_projectctl_bundle(ref_repo)
        env = {**os.environ, "PYTHONPATH": str(ref_repo / "tools/projectctl/src")}
        subprocess.run(
            [
                str(venv_py),
                str(ref_repo / "tools/host/plane-transition/build_policy.py"),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        return activate_policy(
            staged_path, ref_repo, policy_dest, catalog_dest, state_dir
        )
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        finally:
            os.close(lock_fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Durable Plane policy synchronization."
    )
    parser.add_argument("action", choices=["activate", "rollback", "status", "sync"])
    parser.add_argument("--staged", type=Path, default=DEFAULT_STAGING_POLICY)
    parser.add_argument("--ref-repo", type=Path, default=DEFAULT_REF_REPO)
    parser.add_argument("--policy-dest", type=Path, default=DEFAULT_POLICY_DEST)
    parser.add_argument("--catalog-dest", type=Path, default=DEFAULT_CATALOG_DEST)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    args = parser.parse_args(argv)
    try:
        if args.action == "status":
            print(
                json.dumps(
                    freshness_report(args.policy_dest, args.ref_repo, args.state_dir),
                    sort_keys=True,
                )
            )
            return 0
        if os.geteuid() != 0:
            print(json.dumps({"status": "DENIED", "reason": "ROOT_REQUIRED"}))
            return 2
        if args.action == "sync":
            res = sync_from_canonical(
                args.ref_repo,
                args.policy_dest,
                args.catalog_dest,
                args.state_dir,
                args.staged,
            )
            print(json.dumps(res, sort_keys=True))
            return 0
        if args.action == "activate":
            res = activate_policy(
                args.staged,
                args.ref_repo,
                args.policy_dest,
                args.catalog_dest,
                args.state_dir,
            )
        else:
            res = rollback_policy(args.policy_dest, args.catalog_dest, args.state_dir)
        print(json.dumps(res, sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "FAILED", "reason": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
