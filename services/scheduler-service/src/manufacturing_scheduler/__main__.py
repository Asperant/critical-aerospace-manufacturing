"""Runtime CLI entrypoint for manufacturing-scheduler (CHG-152)."""

from __future__ import annotations

import argparse
import os

import uvicorn

from manufacturing_scheduler.api import create_app_from_env
from manufacturing_scheduler.migrate import migrate_from_env


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CAP Manufacturing Scheduler service")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="Run the authenticated Scheduler HTTP API")
    serve.add_argument(
        "--host", default=os.environ.get("CAP_SCHEDULER_HOST", "0.0.0.0")
    )
    serve.add_argument(
        "--port", type=int, default=int(os.environ.get("CAP_SCHEDULER_PORT", "8085"))
    )
    sub.add_parser("migrate", help="Apply least-privilege Scheduler PostgreSQL schema")
    args = parser.parse_args(argv)
    if args.command == "migrate":
        applied = migrate_from_env()
        print(
            "scheduler migration applied" if applied else "scheduler migration verified"
        )
        return 0
    uvicorn.run(
        create_app_from_env(),
        host=args.host,
        port=args.port,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
