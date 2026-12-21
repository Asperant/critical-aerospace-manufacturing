#!/usr/bin/python3
"""Resource-aware preflight check for heavy project operations (Phase 3).

Monitors /tmp (tmpfs) capacity/inodes, disk-backed workspace capacity,
MemAvailable, memory/IO PSI, active swap-in/swap-out rates (distinguishing
allocated swap from active swap thrashing), and D-state process counts.

Never acts as a WP HARD START blocker; restricts heavy runtime operations only.
"""

import contextlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Any

THRESHOLDS = {
    "tmp_free_warn_mb": 2048,
    "tmp_free_crit_mb": 512,
    "workspace_free_warn_gb": 50,
    "workspace_free_crit_gb": 10,
    "mem_avail_warn_mb": 4096,
    "mem_avail_crit_mb": 1536,
    "io_psi_some_warn": 30.0,
    "io_psi_some_crit": 70.0,
    "io_psi_full_crit": 40.0,
    "mem_psi_some_warn": 20.0,
    "mem_psi_some_crit": 50.0,
    "swap_pages_per_sec_crit": 500.0,
    "d_state_warn": 5,
    "d_state_crit": 12,
}


def _read_psi(path: Path) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if not parts:
            continue
        kind = parts[0]
        vals = {}
        for item in parts[1:]:
            if "=" in item:
                k, v = item.split("=", 1)
                with contextlib.suppress(ValueError):
                    vals[k] = float(v)
        out[kind] = vals
    return out


def _read_meminfo() -> dict[str, int]:
    info: dict[str, int] = {}
    p = Path("/proc/meminfo")
    if not p.is_file():
        return info
    for line in p.read_text(encoding="utf-8").splitlines():
        if ":" in line:
            k, rest = line.split(":", 1)
            num = rest.strip().split()[0]
            if num.isdigit():
                info[k] = int(num)  # kB
    return info


def _read_vmstat_swap() -> tuple[int, int]:
    pswpin, pswpout = 0, 0
    p = Path("/proc/vmstat")
    if not p.is_file():
        return pswpin, pswpout
    for line in p.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            if parts[0] == "pswpin":
                pswpin = int(parts[1])
            elif parts[0] == "pswpout":
                pswpout = int(parts[1])
    return pswpin, pswpout


def _count_d_state() -> int:
    count = 0
    proc = Path("/proc")
    if not proc.is_dir():
        return 0
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat_text = (entry / "stat").read_text(encoding="utf-8")
            rparen = stat_text.rfind(")")
            if rparen != -1:
                state = stat_text[rparen + 2 : rparen + 3]
                if state == "D":
                    count += 1
        except OSError:
            pass
    return count


def evaluate_resources(
    *,
    tmp_path: Path = Path("/tmp"),
    workspace_path: Path = Path("/srv/ailab/workspaces"),
    sample_swap_seconds: float = 0.2,
    metrics_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if metrics_override is not None:
        m = metrics_override
    else:
        tmp_st = os.statvfs(tmp_path)
        tmp_free_mb = (tmp_st.f_bavail * tmp_st.f_frsize) / (1024 * 1024)
        tmp_inode_free = tmp_st.f_favail
        ws_usage = shutil.disk_usage(workspace_path)
        ws_free_gb = ws_usage.free / (1024 * 1024 * 1024)
        mem = _read_meminfo()
        mem_avail_mb = mem.get("MemAvailable", 0) / 1024
        swap_total_mb = mem.get("SwapTotal", 0) / 1024
        swap_free_mb = mem.get("SwapFree", 0) / 1024
        io_psi = _read_psi(Path("/proc/pressure/io"))
        mem_psi = _read_psi(Path("/proc/pressure/memory"))
        in1, out1 = _read_vmstat_swap()
        time.sleep(max(0.05, sample_swap_seconds))
        in2, out2 = _read_vmstat_swap()
        swap_rate = ((in2 - in1) + (out2 - out1)) / max(0.05, sample_swap_seconds)
        d_count = _count_d_state()
        m = {
            "tmp_free_mb": round(tmp_free_mb, 1),
            "tmp_inode_free": tmp_inode_free,
            "workspace_free_gb": round(ws_free_gb, 1),
            "mem_avail_mb": round(mem_avail_mb, 1),
            "swap_allocated_pct": round(100.0 * (1 - swap_free_mb / swap_total_mb), 1)
            if swap_total_mb
            else 0.0,
            "swap_pages_per_sec": round(swap_rate, 1),
            "io_psi_some_avg10": io_psi.get("some", {}).get("avg10", 0.0),
            "io_psi_full_avg10": io_psi.get("full", {}).get("avg10", 0.0),
            "mem_psi_some_avg10": mem_psi.get("some", {}).get("avg10", 0.0),
            "d_state_count": d_count,
        }

    warnings: list[str] = []
    criticals: list[str] = []

    if m["tmp_free_mb"] < THRESHOLDS["tmp_free_crit_mb"]:
        criticals.append("TMPFS_CRITICAL_LOW")
    elif m["tmp_free_mb"] < THRESHOLDS["tmp_free_warn_mb"]:
        warnings.append("TMPFS_LOW")

    if m["workspace_free_gb"] < THRESHOLDS["workspace_free_crit_gb"]:
        criticals.append("WORKSPACE_DISK_CRITICAL_LOW")
    elif m["workspace_free_gb"] < THRESHOLDS["workspace_free_warn_gb"]:
        warnings.append("WORKSPACE_DISK_LOW")

    if m["mem_avail_mb"] < THRESHOLDS["mem_avail_crit_mb"]:
        criticals.append("MEM_AVAILABLE_CRITICAL_LOW")
    elif m["mem_avail_mb"] < THRESHOLDS["mem_avail_warn_mb"]:
        warnings.append("MEM_AVAILABLE_LOW")

    if (
        m["io_psi_some_avg10"] >= THRESHOLDS["io_psi_some_crit"]
        or m["io_psi_full_avg10"] >= THRESHOLDS["io_psi_full_crit"]
    ):
        criticals.append("IO_PSI_CRITICAL")
    elif m["io_psi_some_avg10"] >= THRESHOLDS["io_psi_some_warn"]:
        warnings.append("IO_PSI_ELEVATED")

    if m["mem_psi_some_avg10"] >= THRESHOLDS["mem_psi_some_crit"]:
        criticals.append("MEMORY_PSI_CRITICAL")
    elif m["mem_psi_some_avg10"] >= THRESHOLDS["mem_psi_some_warn"]:
        warnings.append("MEMORY_PSI_ELEVATED")

    if m["swap_pages_per_sec"] >= THRESHOLDS["swap_pages_per_sec_crit"]:
        criticals.append("ACTIVE_SWAP_THRASHING")

    if m["d_state_count"] >= THRESHOLDS["d_state_crit"]:
        criticals.append("D_STATE_PROCESS_CRITICAL")
    elif m["d_state_count"] >= THRESHOLDS["d_state_warn"]:
        warnings.append("D_STATE_PROCESS_ELEVATED")

    status = "CRITICAL" if criticals else ("WARNING" if warnings else "OK")
    return {
        "schema_version": "cap-resource-preflight-v1",
        "status": status,
        "heavy_operations_allowed": status != "CRITICAL",
        "criticals": criticals,
        "warnings": warnings,
        "metrics": m,
    }


DEFAULT_HEAVY_LOCK_DIR = Path("/run/cap-heavy-admission")
DEFAULT_HEAVY_LOCK_PATH = DEFAULT_HEAVY_LOCK_DIR / "admission.lock"


_ACTIVE_ADMISSION_INODES: set[tuple[int, int]] = set()


def _ancestor_pids() -> set[int]:
    """Return all ancestor PIDs of the current process via /proc/<pid>/stat."""
    ancestors: set[int] = set()
    cur = os.getppid()
    while cur > 1 and cur not in ancestors:
        ancestors.add(cur)
        try:
            stat_text = Path(f"/proc/{cur}/stat").read_text(encoding="utf-8")
            rparen = stat_text.rfind(")")
            fields = stat_text[rparen + 2 :].split()
            cur = int(fields[1])
        except Exception:
            break
    return ancestors


def _ancestor_holds_lock(target_lock: Path) -> bool:
    """Return True if an ancestor PID currently holds a FLOCK on target_lock in /proc/locks."""
    try:
        st = target_lock.stat()
        ino = st.st_ino
        ancestors = _ancestor_pids()
        if not ancestors:
            return False
        for line in Path("/proc/locks").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) < 6 or parts[1] != "FLOCK":
                continue
            pid = int(parts[4])
            dev_ino = parts[5].split(":")
            if len(dev_ino) == 3 and int(dev_ino[2]) == ino and pid in ancestors:
                return True
    except Exception:
        return False
    return False


def prune_profile_caches(
    tmp_root: Path, max_bytes: int = 10 * 1024**3
) -> dict[str, int]:
    """Bound uv-cache/pip-cache/pytest-of-* size under a profile's disk-backed tmp dir."""
    import shutil

    cache_names = ("uv-cache", "pip-cache")
    targets = [tmp_root / n for n in cache_names if (tmp_root / n).is_dir()]
    targets.extend(p for p in tmp_root.glob("pytest-of-*") if p.is_dir())
    total = 0
    for t in targets:
        for f in t.rglob("*"):
            if f.is_file() and not f.is_symlink():
                total += f.stat().st_size
    removed_bytes = 0
    if total > max_bytes:
        for t in sorted(targets, key=lambda p: p.stat().st_mtime):
            if total - removed_bytes <= max_bytes:
                break
            sz = sum(
                f.stat().st_size
                for f in t.rglob("*")
                if f.is_file() and not f.is_symlink()
            )
            shutil.rmtree(t, ignore_errors=True)
            removed_bytes += sz
    return {"before_bytes": total, "removed_bytes": removed_bytes}


class HeavyWorkloadDenied(RuntimeError):
    """Raised when host resources are CRITICAL or admission lock cannot be acquired."""


def _verify_protected_lock(fd: int, target_lock: Path) -> None:
    """Reject symlinks, non-root lock owners, or developer-writable parent directories."""
    import stat

    parent = target_lock.parent
    pst = parent.stat()
    if pst.st_uid != 0 or (pst.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
        raise HeavyWorkloadDenied(f"UNSAFE_LOCK_DIR:{parent}")
    fst = os.fstat(fd)
    if fst.st_uid != 0 or not stat.S_ISREG(fst.st_mode):
        raise HeavyWorkloadDenied(f"UNSAFE_LOCK_INODE:{target_lock}")


def heavy_workload_admission(
    *,
    label: str = "heavy-op",
    lock_path: Path | None = None,
    timeout_seconds: float = 30.0,
    preflight_fn=None,
    verify_root: bool | None = None,
):
    """Context manager serializing heavy disk/memory workloads across all 4 profiles.

    - Uses root-protected /run/cap-heavy-admission/admission.lock (no env-var bypass).
    - Repeats resource preflight AFTER lock acquisition and immediately before execution.
    - Keeps the flock open for the full workload lifetime including child subprocesses.
    """
    import contextlib
    import fcntl
    import time

    @contextlib.contextmanager
    def _mgr():
        use_default = lock_path is None
        must_verify = verify_root if verify_root is not None else use_default
        target_lock = DEFAULT_HEAVY_LOCK_PATH if use_default else lock_path
        assert target_lock is not None

        if use_default:
            if not DEFAULT_HEAVY_LOCK_DIR.is_dir() or not target_lock.is_file():
                raise HeavyWorkloadDenied(
                    f"ADMISSION_LOCK_NOT_PROVISIONED:{target_lock}"
                )
        else:
            target_lock.parent.mkdir(parents=True, exist_ok=True)

        # Nested reentrancy: same process or true ancestor holding this exact lock inode
        if target_lock.exists():
            st_key = (target_lock.stat().st_dev, target_lock.stat().st_ino)
            if _ancestor_holds_lock(target_lock):
                pf = (
                    preflight_fn() if preflight_fn is not None else evaluate_resources()
                )
                if not pf.get("heavy_operations_allowed", False):
                    raise HeavyWorkloadDenied(
                        "RESOURCE_PRESSURE_CRITICAL:"
                        + ",".join(pf.get("criticals", []))
                    )
                yield pf
                return

        flags = os.O_RDWR | os.O_NOFOLLOW
        if not use_default:
            flags |= os.O_CREAT
        fd = os.open(target_lock, flags, 0o660)
        locked = False
        try:
            if must_verify:
                _verify_protected_lock(fd, target_lock)
            deadline = time.monotonic() + max(0.1, timeout_seconds)
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise HeavyWorkloadDenied(f"ADMISSION_BUSY:{label}") from None
                    time.sleep(0.1)

            # Repeat preflight AFTER acquiring lock and immediately before execution
            pf = preflight_fn() if preflight_fn is not None else evaluate_resources()
            if not pf.get("heavy_operations_allowed", False):
                raise HeavyWorkloadDenied(
                    "RESOURCE_PRESSURE_CRITICAL:" + ",".join(pf.get("criticals", []))
                )
            st_key = (os.fstat(fd).st_dev, os.fstat(fd).st_ino)
            _ACTIVE_ADMISSION_INODES.add(st_key)
            try:
                yield pf
            finally:
                _ACTIVE_ADMISSION_INODES.discard(st_key)
        finally:
            try:
                if locked:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    return _mgr()


def run_admitted_subprocess(
    cmd: list[str],
    *,
    label: str = "cap-heavy-run",
    timeout_seconds: float = 60.0,
) -> int:
    """Execute cmd while holding heavy_workload_admission for its complete lifetime."""
    import subprocess

    with heavy_workload_admission(label=label, timeout_seconds=timeout_seconds):
        proc = subprocess.run(cmd)
        return proc.returncode


if __name__ == "__main__":
    import sys

    if len(sys.argv) >= 3 and sys.argv[1] == "--exec":
        sep = sys.argv.index("--") if "--" in sys.argv else 1
        cmd = sys.argv[sep + 1 :] if sep > 1 else sys.argv[2:]
        if not cmd:
            raise SystemExit(2)
        try:
            raise SystemExit(run_admitted_subprocess(cmd, label=Path(cmd[0]).name))
        except HeavyWorkloadDenied as exc:
            print(json.dumps({"status": "DENIED", "reason": str(exc)}, sort_keys=True))
            raise SystemExit(2) from None
    res = evaluate_resources()
    print(json.dumps(res, sort_keys=True))
    raise SystemExit(2 if res["status"] == "CRITICAL" else 0)
