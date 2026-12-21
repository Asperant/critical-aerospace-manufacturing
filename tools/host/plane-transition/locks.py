#!/usr/bin/python3
"""Separated lock domains and rate-limiter pacing (CHG-108 / F-005).

Lock hierarchy (preventing deadlocks):
1. Policy installation lock (/run/cap-plane-policy.lock)
2. Per-WP mutation lock (/run/cap-plane-locks/<WP_ID>.lock)
3. Lease registry lock (/run/cap-plane-lease.lock)
4. Audit append lock (on audit.jsonl fd)
Read-only health inspection never acquires exclusive WP mutation locks.
"""

import contextlib
import fcntl
import os
import re
import threading
import time
from pathlib import Path

WP_RE = re.compile(r"^WP-[A-Z0-9]+-[0-9]{3}$")
DEFAULT_WP_LOCK_DIR = Path("/run/cap-plane-locks")


class PlaneRateLimiter:
    """Thread-safe token-bucket pacing replacing global sleep(1.25)."""

    def __init__(self, min_interval_seconds: float = 0.25) -> None:
        self.min_interval = min_interval_seconds
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> float:
        with self._lock:
            now = time.monotonic()
            delay = max(0.0, self._last + self.min_interval - now)
            if delay > 0:
                time.sleep(delay)
            self._last = time.monotonic()
            return delay


@contextlib.contextmanager
def wp_mutation_lock(
    wp_id: str, lock_dir: Path = DEFAULT_WP_LOCK_DIR, *, require_root: bool = True
):
    if not WP_RE.fullmatch(wp_id):
        raise ValueError(f"INVALID_WP_LOCK_ID:{wp_id}")
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / f"{wp_id}.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as handle:
        if require_root and os.fstat(handle.fileno()).st_uid != 0:
            raise PermissionError("UNSAFE_LOCK_OWNER")
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield lock_path
