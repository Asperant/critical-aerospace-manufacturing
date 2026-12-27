"""Authenticated FastAPI server entrypoint for WP-AUTO-006 workflow history read API."""

from __future__ import annotations

import os
import sys

import uvicorn

from automation.workflow_history import (
    WorkflowHistoryError,
    create_workflow_history_app_from_env,
)


def main() -> int:
    try:
        app = create_workflow_history_app_from_env(os.environ)
    except (WorkflowHistoryError, RuntimeError) as error:
        print(f"automation history API unavailable: {error}", file=sys.stderr)
        return 2
    host = os.environ.get("CAP_AUTOMATION_HISTORY_HOST", "0.0.0.0")
    port = int(os.environ.get("CAP_AUTOMATION_HISTORY_PORT", "8086"))
    uvicorn.run(app, host=host, port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
