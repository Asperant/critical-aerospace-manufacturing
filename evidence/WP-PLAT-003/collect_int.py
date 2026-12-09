"""Produce RUN-PLAT-003-INT-NNN: TEST-DEP-PLATFORM at INTEGRATION (EV-L3) on the shared host.

Run from the repository root on a clean checkout, with the operator's migration identity:

    CAP_MIGRATION_DSN=... CAP_RUNTIME_ROLE=cap_core_runtime \
    uv run --project ci --locked python evidence/WP-PLAT-003/collect_int.py <release-run-id> NNN

It deploys the ReleaseManifest of a main `release` run into the host's `cap-platform`
environment through the formal deploy path (`python -m cap_release deploy`: preflight,
migrate, rollout of the `full` profile, health, REAL smoke) from a clean worktree of the
release commit, then records what TEST-DEP-PLATFORM asks: the host is x86-64 Linux, the
runtime is Docker/Compose only (no Kubernetes, no VM layer started by the platform, no
paid-cloud endpoint), every long-running service of the `full` profile runs and is
healthy, the 05 readiness checklist and the memory in use. Every command is a real
invocation; output is recorded as observed. Secrets, host paths and the host name are
replaced with placeholders. The environment stays up afterwards.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = "Asperant/critical-aerospace-manufacturing"
ANSI = re.compile(r"\x1b\[[0-9;]*m")
PROJECT = "label=com.docker.compose.project=cap-platform"
KUBERNETES = ("kubectl", "kubelet", "k3s", "k0s", "microk8s", "minikube", "kind")
# Hosted services a v1 runtime must not need (NFR-DEP-006); image registries are not runtime.
CLOUD_ENDPOINTS = re.compile(
    r"amazonaws\.com|azure\.com|windows\.net|googleapis\.com|cloud\.google\.com"
)


def sh(
    *argv: str, cwd: Path | None = None, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv), capture_output=True, text=True, check=False, cwd=cwd, env=env
    )


def main() -> int:
    if len(sys.argv) != 3 or not sys.argv[1].isdigit() or not sys.argv[2].isdigit():
        print("usage: collect_int.py <release-run-id> NNN", file=sys.stderr)
        return 2
    release_run, number = sys.argv[1], sys.argv[2]
    run_id = f"RUN-PLAT-003-INT-{number}"
    root = Path(sh("git", "rev-parse", "--show-toplevel").stdout.strip())
    os.chdir(root)
    if sh("git", "status", "--porcelain").stdout.strip():
        print("Refusing to run: commit or stash local changes first.", file=sys.stderr)
        return 2
    out = root / "evidence" / "WP-PLAT-003" / run_id
    out.mkdir(parents=True, exist_ok=False)
    work = Path(tempfile.mkdtemp(prefix="plat003-"))
    replacements = [
        (str(Path.home()), "<home>"),
        (str(root), "<repo>"),
        (str(work), "<tmp>"),
        (socket.gethostname(), "<host>"),
    ]
    replacements += [
        (value, "<redacted>")
        for name, value in os.environ.items()
        if len(value) >= 8
        and name.endswith(("_PASSWORD", "_SECRET", "_DSN", "_API_KEY"))
    ]

    def clean(text: str) -> str:
        text = ANSI.sub("", text)
        for old, new in replacements:
            text = text.replace(old, new)
        return (
            "\n".join(line.rstrip() for line in text.splitlines()).rstrip("\n") + "\n"
        )

    def save(name: str, text: str) -> None:
        (out / name).write_text(clean(text), encoding="utf-8")

    checks: dict[str, dict[str, Any]] = {}

    def check(name: str, passed: bool, observed: str, file: str) -> None:
        checks[name] = {
            "result": "PASS" if passed else "FAIL",
            "observed": observed,
            "file": file,
        }
        print(f"{name:<28} {'PASS' if passed else 'FAIL'}  {observed}")

    # 1. the host platform
    os_release = dict(
        line.split("=", 1)
        for line in Path("/etc/os-release").read_text("utf-8").splitlines()
        if "=" in line
    )
    virt = sh("systemd-detect-virt").stdout.strip() or "unknown"
    docker_info = sh(
        "docker",
        "info",
        "--format",
        "{{.OperatingSystem}} | {{.OSType}} | {{.Architecture}} | {{.ServerVersion}}",
    ).stdout.strip()
    compose_version = sh("docker", "compose", "version", "--short").stdout.strip()
    k8s_binaries = sorted(name for name in KUBERNETES if shutil.which(name))
    k8s_processes = sh("pgrep", "-l", "-x", "kubelet|k3s|k3s-server|k0s").stdout.strip()
    host = {
        "machine": platform.machine(),
        "kernel": platform.release(),
        "os": os_release.get("PRETTY_NAME", "").strip('"'),
        "docker": docker_info,
        "compose": compose_version,
        "systemd_detect_virt": virt,
        "kubernetes_binaries": k8s_binaries,
        "kubernetes_processes": k8s_processes,
    }
    save("host.json", json.dumps(host, indent=2))
    check(
        "x86-64 Linux",
        platform.machine() == "x86_64" and sys.platform == "linux",
        f"{platform.machine()}, {host['os']}",
        "host.json",
    )
    check(
        "Docker/Compose runtime",
        bool(compose_version) and "linux" in docker_info,
        f"Docker {docker_info.split(' | ')[-1]}, Compose {compose_version}",
        "host.json",
    )
    check(
        "no Kubernetes",
        not k8s_binaries and not k8s_processes,
        f"binaries {k8s_binaries or 'none'}, processes {k8s_processes or 'none'}",
        "host.json",
    )

    # 2. the formal deployment of the release
    mdir = work / "manifest"
    done = sh(
        "gh",
        "run",
        "download",
        release_run,
        "-R",
        REPO,
        "-D",
        str(mdir),
        "--pattern",
        "release-manifest-*",
    )
    manifest_path = next(mdir.rglob("release-manifest.json"), None)
    if done.returncode != 0 or manifest_path is None:
        print(done.stderr, file=sys.stderr)
        return 2
    manifest = json.loads(manifest_path.read_text("utf-8"))
    commit = manifest["source"]["commit"]
    save("release-manifest.json", json.dumps(manifest, indent=2, sort_keys=True))
    tree = work / "host-checkout"
    sh("git", "fetch", "--quiet", "origin", "main")
    done = sh("git", "worktree", "add", "--detach", str(tree), commit)
    if done.returncode != 0:
        print(done.stderr, file=sys.stderr)
        return 2
    env = {**os.environ, "PYTHONPATH": "tools/release/src"}
    uv = ["uv", "run", "--project", "ci", "--locked", "python", "-m", "cap_release"]
    try:
        deployed = sh(
            *uv, "deploy", "--manifest", str(manifest_path), cwd=tree, env=env
        )
        save("deploy.stderr.txt", deployed.stderr)
        try:
            record = json.loads(deployed.stdout)
        except ValueError:
            record = {}
        save("deploy.record.json", json.dumps(record, indent=2, sort_keys=True))
        stages = {s["stage"]: s["result"] for s in record.get("stages", [])}
        check(
            "formal deployment",
            record.get("result") == "SUCCEEDED",
            f"{record.get('result')} {stages}",
            "deploy.record.json",
        )

        # 3. the composition that runs
        rendered = sh(
            "docker",
            "compose",
            "-f",
            "infra/compose/compose.yaml",
            "--profile",
            "full",
            "config",
            "--format",
            "json",
            cwd=tree,
            env=env,
        )
        services = (
            json.loads(rendered.stdout)["services"] if rendered.returncode == 0 else {}
        )
        long_running = sorted(
            n for n, s in services.items() if s.get("restart") != "no"
        )
        ps = sh(
            "docker",
            "ps",
            "-a",
            "--filter",
            PROJECT,
            "--format",
            '{{.Label "com.docker.compose.service"}}\t{{.Image}}\t{{.State}}\t{{.Status}}',
        )
        save("containers.txt", ps.stdout)
        state = {}
        for line in ps.stdout.splitlines():
            name, _image, running, status = line.split("\t")
            state[name] = (running, status)
        unhealthy = [
            n
            for n in long_running
            if n not in state
            or state[n][0] != "running"
            or "(healthy)" not in state[n][1]
        ]
        check(
            "full profile healthy",
            bool(long_running) and not unhealthy,
            f"{len(long_running) - len(unhealthy)}/{len(long_running)} long-running services healthy"
            + (f"; not healthy: {unhealthy}" if unhealthy else ""),
            "containers.txt",
        )
        cloud = sorted(set(CLOUD_ENDPOINTS.findall(rendered.stdout)))
        check(
            "no paid-cloud endpoint",
            rendered.returncode == 0 and not cloud,
            f"hosted endpoints in the rendered `full` composition: {cloud or 'none'}",
            "record.json",
        )

        readiness = sh("infra/compose/stack.sh", "readiness", cwd=tree, env=env)
        save("readiness.txt", readiness.stdout + readiness.stderr)
        check(
            "05 readiness checklist",
            readiness.returncode == 0,
            f"exit {readiness.returncode}",
            "readiness.txt",
        )
        stats = sh(
            "docker",
            "stats",
            "--no-stream",
            "--format",
            "{{.Name}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.CPUPerc}}",
        )
        save(
            "memory.txt",
            "\n".join(
                row
                for row in stats.stdout.splitlines()
                if row.startswith("cap-platform-")
            ),
        )
    finally:
        sh("git", "worktree", "remove", "--force", str(tree))
        shutil.rmtree(work, ignore_errors=True)

    passed = all(c["result"] == "PASS" for c in checks.values())
    summary = {
        "run_id": run_id,
        "work_package": "WP-PLAT-003",
        "verification_family": "TEST-DEP-PLATFORM",
        "kind": "INTEGRATION run (EV-L3, shared host): a main-derived release deployed into the "
        "cap-platform environment through the formal deploy path",
        "boundary_mode": "REAL",
        "code_revision": sh("git", "rev-parse", "HEAD").stdout.strip(),
        "release_run": release_run,
        "release_id": manifest["release_id"],
        "release_commit": commit,
        "deployment_record": record.get("record_id"),
        "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "host": host,
        "checks": checks,
        "result": "PASS" if passed else "FAIL",
    }
    (out / "record.json").write_text(
        clean(json.dumps(summary, indent=2, ensure_ascii=False)), "utf-8"
    )
    print(f"Recorded {run_id}: {summary['result']}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
