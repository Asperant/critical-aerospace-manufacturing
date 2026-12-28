"""Continuously publish recoverable Simulator physical-state cuts."""

import time
from pathlib import Path

from .seed import _publish_initial_physical_cut

PUBLISH_INTERVAL_SECONDS = 15
READY_MARKER = Path("/tmp/cap-demo-simulator-producer.ready")


def produce_once() -> None:
    """Run a deterministic Simulator cut against the current canonical Core cut."""
    _publish_initial_physical_cut(force_refresh=True)
    READY_MARKER.touch()


def main() -> None:
    while True:
        produce_once()
        time.sleep(PUBLISH_INTERVAL_SECONDS)


if __name__ == "__main__":
    main()
