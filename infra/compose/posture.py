"""WP-SEC-002 container runtime posture (TEST-SEC-CONTAINER).

Every platform container must run without Linux capabilities, with
``no-new-privileges`` and not privileged, as a non-root account. The exceptions
are listed here with their reason, so the definition test and the live check
read the same table.

    docker inspect $(docker compose ps -aq) | python3 posture.py

checks the running containers and exits 1 on any violation. A non-root user
with every capability dropped and ``no-new-privileges`` cannot become root again,
so the configured user is the effective one.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Mapping
from typing import Any

# Images that run as root inside the container and keep data in a volume that
# existing hosts created as root. They still drop every capability, so root in
# them cannot override file ownership or permissions.
ROOT_SERVICES = {
    "nats": "nats image runs as root; its JetStream volume is root-owned",
    "qdrant": "qdrant image runs as 0:0; its storage volume is root-owned",
    "seaweedfs": "seaweedfs image runs as root; its data volume is root-owned",
}
# The only capabilities a service may add back, each for one stated reason.
ALLOWED_CAPABILITIES = {
    "seaweedfs": {"DAC_READ_SEARCH"},  # read the host-owned 0600 s3.json mount
}
NO_NEW_PRIVILEGES = "no-new-privileges:true"


def is_root(user: str | None) -> bool:
    """An empty user means the image default, which is root unless proven otherwise."""
    name = (user or "").split(":", 1)[0].strip()
    return name in {"", "0", "root"}


def violations(
    service: str,
    *,
    user: str | None,
    privileged: bool,
    cap_drop: Iterable[str],
    cap_add: Iterable[str],
    security_opt: Iterable[str],
) -> list[str]:
    found: list[str] = []
    if privileged:
        found.append(f"{service}: privileged")
    if "ALL" not in {c.upper() for c in cap_drop}:
        found.append(f"{service}: capabilities not dropped (cap_drop ALL)")
    extra = {
        c.upper().removeprefix("CAP_") for c in cap_add
    } - ALLOWED_CAPABILITIES.get(service, set())
    if extra:
        found.append(f"{service}: unexpected capabilities {sorted(extra)}")
    if NO_NEW_PRIVILEGES not in set(security_opt):
        found.append(f"{service}: {NO_NEW_PRIVILEGES} missing")
    if is_root(user) and service not in ROOT_SERVICES:
        found.append(f"{service}: runs as root (user {user!r})")
    if not is_root(user) and service in ROOT_SERVICES:
        found.append(f"{service}: listed as a root exception but runs as {user!r}")
    return found


def declared(services: Mapping[str, Any]) -> list[str]:
    """Violations in a Compose ``services`` mapping."""
    found: list[str] = []
    for name, svc in sorted(services.items()):
        found += violations(
            name,
            user=svc.get("user"),
            privileged=bool(svc.get("privileged")),
            cap_drop=svc.get("cap_drop") or [],
            cap_add=svc.get("cap_add") or [],
            security_opt=svc.get("security_opt") or [],
        )
    return found


def running(containers: Iterable[Mapping[str, Any]]) -> tuple[list[str], list[str]]:
    """(rows, violations) for ``docker inspect`` records of Compose containers."""
    rows: list[str] = []
    found: list[str] = []
    for c in containers:
        host = c.get("HostConfig") or {}
        config = c.get("Config") or {}
        service = (config.get("Labels") or {}).get("com.docker.compose.service")
        if not service:
            found.append(f"{c.get('Name', '?')}: not a Compose service container")
            continue
        user = config.get("User")
        rows.append(
            f"{service:22} user={user or 'root(image default)':12} "
            f"cap_add={sorted(host.get('CapAdd') or [])} "
            f"privileged={bool(host.get('Privileged'))}"
        )
        found += violations(
            service,
            user=user,
            privileged=bool(host.get("Privileged")),
            cap_drop=host.get("CapDrop") or [],
            cap_add=host.get("CapAdd") or [],
            security_opt=host.get("SecurityOpt") or [],
        )
    return rows, found


def main() -> int:
    containers = json.load(sys.stdin)
    if not containers:
        print("posture: no containers to check", file=sys.stderr)
        return 1
    rows, found = running(containers)
    print("\n".join(rows))
    for line in found:
        print(f"VIOLATION {line}", file=sys.stderr)
    print(f"posture: {len(rows)} containers, {len(found)} violations")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
