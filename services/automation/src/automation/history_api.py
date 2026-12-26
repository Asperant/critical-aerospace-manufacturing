"""Authenticated FastAPI server entrypoint for WP-AUTO-006 workflow history read API."""

from __future__ import annotations

import logging
import os
import sys

import uvicorn

from automation.history_telemetry import configure_history_telemetry
from automation.workflow_history import (
    WorkflowHistoryError,
    create_workflow_history_app_from_env,
)

LOGGER = logging.getLogger("automation.history_api")


def main() -> int:
    try:
        telemetry = configure_history_telemetry()
    except ValueError as error:
        print(f"automation history API unavailable: {error}", file=sys.stderr)
        return 2
    try:
        try:
            app = create_workflow_history_app_from_env(os.environ)
        except (WorkflowHistoryError, RuntimeError) as error:
            # These messages name a missing or rejected setting, never its value.
            LOGGER.error(
                f"automation history API unavailable: {error}",
                extra={
                    "event_name": "automation.history_api_unavailable",
                    "error_code": "HISTORY_API_CONFIG_REJECTED",
                    "error_type": type(error).__name__,
                },
            )
            return 2
        host = os.environ.get("CAP_AUTOMATION_HISTORY_HOST", "0.0.0.0")
        port = int(os.environ.get("CAP_AUTOMATION_HISTORY_PORT", "8086"))
        # Uvicorn logs through the root handler; its access log would repeat
        # query strings, so the request events replace it.
        uvicorn.run(app, host=host, port=port, log_config=None, access_log=False)
        return 0
    finally:
        telemetry.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
