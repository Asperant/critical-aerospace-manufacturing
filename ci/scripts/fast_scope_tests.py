"""Run bounded, changed-scope regression tests for the PR required gate."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TIMEOUT = 90
PYTEST = ["uv", "run", "--project", "ci", "--locked", "python", "-m", "pytest"]
PYTHON = ["uv", "run", "--project", "ci", "--locked", "python"]


def changed_paths() -> list[str]:
    base = os.environ.get("FAST_GATE_BASE")
    if not base:
        raise SystemExit("FAST_GATE_BASE is required for pull-request scope selection")
    result = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        cwd=ROOT,
        check=True,
        text=True,
        capture_output=True,
    )
    return [line for line in result.stdout.splitlines() if line]


def run(label: str, command: list[str]) -> None:
    print(f"FAST_SCOPE {label}: {' '.join(command)}", flush=True)
    pf_path = Path("/usr/local/libexec/resource_preflight.py")
    if os.environ.get("GITHUB_ACTIONS") != "true" and pf_path.is_file():
        import importlib.util as _ilu

        spec = _ilu.spec_from_file_location("cap_resource_preflight", str(pf_path))
        if spec and spec.loader:
            mod = _ilu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            with mod.heavy_workload_admission(
                label=f"fast-scope:{label}", timeout_seconds=60.0
            ):
                subprocess.run(
                    ["timeout", "--signal=TERM", str(TIMEOUT), *command],
                    cwd=ROOT,
                    check=True,
                )
            return
    subprocess.run(
        ["timeout", "--signal=TERM", str(TIMEOUT), *command], cwd=ROOT, check=True
    )


def main() -> int:
    paths = changed_paths()
    selected: list[tuple[str, list[str]]] = []

    if any(path.startswith("tools/host/plane-queue/") for path in paths):
        selected.append(
            (
                "plane-queue",
                [
                    *PYTHON,
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tools/host/plane-queue",
                    "-p",
                    "test_*.py",
                ],
            )
        )
    if any(path.startswith("tools/host/plane-transition/") for path in paths):
        selected.append(
            (
                "plane-transition",
                [
                    *PYTHON,
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tools/host/plane-transition",
                    "-p",
                    "test_*.py",
                ],
            )
        )
    if any(
        path.startswith("tools/projectctl/src/projectctl/execution_queue.py")
        for path in paths
    ):
        selected.append(
            (
                "projectctl-execution-queue",
                [
                    *PYTEST,
                    "tools/projectctl/tests/test_execution_queue.py",
                    "tools/projectctl/tests/test_health.py",
                    "-q",
                ],
            )
        )
    elif any(path.startswith("tools/projectctl/") for path in paths):
        projectctl_test_paths = {
            path for path in paths if path.startswith("tools/projectctl/tests/")
        }
        projectctl_suite: list[str] = []
        if any(
            path
            in {
                "tools/projectctl/src/projectctl/gates.py",
                "tools/projectctl/src/projectctl/post_merge_evidence.py",
            }
            for path in paths
        ):
            projectctl_suite.append("tools/projectctl/tests/test_gates.py")
        elif "tools/projectctl/src/projectctl/plane_import.py" in paths:
            projectctl_suite.extend(
                [
                    "tools/projectctl/tests/test_plane_import.py",
                    "tools/projectctl/tests/test_control_plane.py",
                ]
            )
        projectctl_suite.extend(sorted(projectctl_test_paths - set(projectctl_suite)))
        if not projectctl_suite:
            projectctl_suite = [
                "tools/projectctl/tests/test_cli.py",
                "tools/projectctl/tests/test_project.py",
            ]
        if "tools/projectctl/src/projectctl/plane_import.py" in paths:
            label = "projectctl-plane-import"
        elif any(
            path
            in {
                "tools/projectctl/src/projectctl/gates.py",
                "tools/projectctl/src/projectctl/post_merge_evidence.py",
            }
            for path in paths
        ):
            label = "projectctl-gates"
        elif projectctl_test_paths:
            label = "projectctl-changed-tests"
        else:
            label = "projectctl-focused"
        for test_file in projectctl_suite:
            if test_file.endswith("test_cli.py"):
                selected.append(
                    (
                        f"{label}:test_cli_core",
                        [*PYTEST, test_file, "-k", "not metadata", "-q"],
                    )
                )
                selected.append(
                    (
                        f"{label}:test_cli_meta",
                        [*PYTEST, test_file, "-k", "metadata", "-q"],
                    )
                )
            else:
                selected.append(
                    (f"{label}:{Path(test_file).stem}", [*PYTEST, test_file, "-q"])
                )
    if any(
        path.startswith("ci/") or path.startswith(".github/workflows/")
        for path in paths
    ):
        selected.append(
            (
                "ci-policy",
                [
                    *PYTEST,
                    "ci/tests/test_test_strategy.py",
                    "ci/tests/test_contract_ci_gate.py",
                    "-q",
                ],
            )
        )
    if any(path.startswith("packages/contracts/") for path in paths):
        selected.append(("contracts", ["python", "ci/scripts/check_contracts.py"]))

    if not selected:
        print(
            "FAST_SCOPE no specialized test family; canonical validation remains required"
        )
    for label, command in selected:
        run(label, command)
    print(f"FAST_SCOPE selected={len(selected)} changed_files={len(paths)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
