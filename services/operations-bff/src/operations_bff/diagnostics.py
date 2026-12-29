"""Environment, release and capability health diagnostics (WP-UI-009, FR-UI-009).

The view answers "which environment and release am I looking at, and which
capabilities are degraded". Identity comes from the same validated telemetry
resource the BFF already reports under; a missing release is UNKNOWN, never
guessed. Capability health reuses the platform SystemHealth aggregation
(WP-OBS-003): each deployable is probed through its own readiness contract and
a deployable without an HTTP health surface reachable from the BFF is NO_DATA,
never healthy. The view is diagnostic only and grants no control.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from cap_observability.system_health import (
    Fetch,
    Observation,
    Target,
    http_fetch,
    observe,
    system_status,
)

from .observability import SERVICE, SERVICE_VERSION

CONTRACT_VERSION = "bff.diagnostics.v1"
PROBE_TIMEOUT_S = 2.0
_NO_DOCKER = "not observable from the BFF (container health only)"


def _instant(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class DiagnosticsService:
    """Builds ``bff.diagnostics.v1`` from the telemetry resource and health probes."""

    def __init__(
        self,
        resource: Mapping[str, str],
        targets: Sequence[Target],
        *,
        fetch: Fetch = http_fetch,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        timeout: float = PROBE_TIMEOUT_S,
    ) -> None:
        if any(t.deployable == SERVICE for t in targets):
            raise ValueError(f"{SERVICE} reports itself; do not list it as a target")
        self.environment_id = resource["deployment.environment.name"]
        self.environment_class = resource.get("cap.environment.class", "LOCAL")
        self.release_id = resource.get("cap.release.id")
        self.targets = tuple(targets)
        self.fetch = fetch
        self.clock = clock
        self.timeout = timeout

    def _observe(self, target: Target) -> Observation:
        if target.probe == "docker":
            # The BFF has no container-runtime access and must not get it.
            return Observation(
                target.deployable, target.criticality, "NO_DATA", _NO_DOCKER
            )
        return observe(target, fetch=self.fetch, timeout=self.timeout)

    def view(self) -> dict[str, Any]:
        own = Observation(SERVICE, "REQUIRED", "READY", "serving this response")
        if self.targets:
            with ThreadPoolExecutor(max_workers=min(8, len(self.targets))) as pool:
                observed = list(pool.map(self._observe, self.targets))
        else:
            observed = []
        observations = [own, *observed]
        return {
            "contract_version": CONTRACT_VERSION,
            "generated_at": _instant(self.clock()),
            "environment": {
                "environment_id": self.environment_id,
                "environment_class": self.environment_class,
            },
            "release": {
                "status": "KNOWN" if self.release_id else "UNKNOWN",
                "release_id": self.release_id or None,
                "bff_version": SERVICE_VERSION,
            },
            "system_status": system_status(observations),
            "capabilities": [
                {
                    "deployable": item.deployable,
                    "criticality": item.criticality,
                    "status": item.status,
                    "detail": item.detail[:256],
                }
                for item in observations
            ],
        }
