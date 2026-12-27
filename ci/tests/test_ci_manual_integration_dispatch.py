"""WP-CICD-001: explicit manual real-service integration runs remain required."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text("utf-8"))
TRIGGERS = WORKFLOW.get("on", WORKFLOW.get(True, {}))


def test_dispatch_flag_is_opt_in_and_boolean() -> None:
    dispatch = TRIGGERS["workflow_dispatch"]
    option = dispatch["inputs"]["run_integration"]

    assert option["type"] == "boolean"
    assert option["default"] is False
    assert option["required"] is False


def test_manual_opt_in_runs_the_existing_real_integration_job() -> None:
    job_if = WORKFLOW["jobs"]["integration"]["if"]

    assert "github.event_name == 'workflow_dispatch'" in job_if
    assert "inputs.run_integration" in job_if
    assert "needs.scope.outputs.integration == 'true'" in job_if
    assert "github.event_name != 'pull_request'" in job_if


def test_gate_requires_integration_when_manually_requested() -> None:
    gate = WORKFLOW["jobs"]["gate"]
    step: dict[str, Any] = next(item for item in gate["steps"] if "run" in item)

    assert "RUN_INTEGRATION" in step["env"]
    assert 'event_name == "workflow_dispatch"' in step["run"]
    assert 'os.environ.get("RUN_INTEGRATION", "false").lower() == "true"' in step[
        "run"
    ]
    assert 'expected.add("integration")' in step["run"]
