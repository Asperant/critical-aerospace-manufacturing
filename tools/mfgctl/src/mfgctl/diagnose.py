"""``mfgctl diagnose bundle`` — a shareable diagnostics archive (01 Item 74 §39).

Hook for NFR-DX-008 (bundle ≤ 2 min, unredacted secrets = 0). The bundle is
built from mfgctl's own read-only observations, never from arbitrary files:

- ``doctor.json``: the doctor report;
- ``git.txt``: HEAD, branch and ``git status --short``;
- ``timings.json``: timing summary and the latest records;
- ``versions.json``: mfgctl, Python and platform versions, registry presence.

Environment variables and repository files (``.env`` included) are never
collected. Every text is passed through ``redact`` before it is written, and
the bundle is written to the user's state directory, not into the repository.
Review a bundle before sharing it; redaction is defence in depth.

WP-OBS-005 (NFR-OBS-006, NFR-DX-008): ``assemble`` also redacts the exact
known secret values (secret-named environment variables and the platform
``credentials.env``), then re-scans every file and refuses to produce a bundle
if any credential shape or known value survived (fail closed). ``bundle.json``
records the generation duration against the 2-minute bound together with the
release/environment/hardware/workload binding; no secret value or count of
matches per value is ever written.
"""

from __future__ import annotations

import hashlib
import io
import json
import platform
import re
import tarfile
import time
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from mfgctl import __version__, registry, timing
from mfgctl.doctor import Environment, render_json, run_doctor

SCHEMA = "mfgctl.diagnose/v1"
BUNDLE_SCHEMA = "mfgctl.diagnose-bundle/v1"
MEASUREMENT_SCHEMA = "mfgctl.diagnose-measurement/v1"
MANIFEST = "bundle.json"
THRESHOLD_SECONDS = 120.0
MIN_KNOWN_LENGTH = 8
SECRET_NAME = re.compile(
    r"(?i)(passw(or)?d|secret|token|api_?key|access_?key|private_?key|credential|dsn)"
)
LATEST_RECORDS = 50
REDACTED = "[REDACTED]"
PATTERNS = (
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S
    ),
)
NOT_A_VALUE = re.compile(r"(?i)_(file|path|dir)$")  # points at a secret, is not one
KEY_VALUE = re.compile(
    r"(?i)\b((?:password|passwd|secret|token|api[_-]?key|access[_-]?key)\w*\s*[=:]\s*)"
    r"(\"[^\"]*\"|'[^']*'|\S+)"
)
URL_CREDENTIALS = re.compile(r"(\b[a-z][a-z0-9+.-]*://)([^/\s:@]+):([^/\s@]+)@")
BEARER = re.compile(r"(\bBearer\s+)[A-Za-z0-9._~+/=-]{16,}")


class BundleLeakError(RuntimeError):
    """A secret survived redaction; no bundle is written."""

    def __init__(self, findings: list[str]) -> None:
        super().__init__("; ".join(findings))
        self.findings = findings


def credentials_files(environ: Mapping[str, str]) -> list[Path]:
    """``CAP_CREDENTIALS_FILE`` or the platform state dir's ``credentials.env``."""
    if environ.get("CAP_CREDENTIALS_FILE"):
        return [Path(environ["CAP_CREDENTIALS_FILE"]).expanduser()]
    base = environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    default = Path(base).expanduser() / "cap-platform" / "credentials.env"
    return [default] if default.is_file() else []


def known_secrets(environ: Mapping[str, str], files: Iterable[Path]) -> list[str]:
    """Exact values to remove: every credentials-file value, secret-named env vars.

    Longest first so a value containing another is removed whole.
    """
    values: set[str] = set()
    for name, value in environ.items():
        if (
            SECRET_NAME.search(name)
            and not NOT_A_VALUE.search(name)
            and len(value) >= MIN_KNOWN_LENGTH
        ):
            values.add(value)
    for path in files:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            value = line.partition("=")[2].strip().strip("'\"")
            if len(value) >= MIN_KNOWN_LENGTH:
                values.add(value)
    return sorted(values, key=lambda v: (-len(v), v))


def _forms(value: str) -> list[str]:
    return sorted({value, quote(value, safe="")}, key=lambda v: -len(v))


def redact(text: str, known: Iterable[str] = ()) -> str:
    for value in known:
        for form in _forms(value):
            text = text.replace(form, REDACTED)
    for pattern in PATTERNS:
        text = pattern.sub(REDACTED, text)
    text = BEARER.sub(lambda m: m.group(1) + REDACTED, text)
    text = KEY_VALUE.sub(lambda m: m.group(1) + REDACTED, text)
    return URL_CREDENTIALS.sub(lambda m: f"{m.group(1)}{m.group(2)}:{REDACTED}@", text)


def leaks(files: Mapping[str, str], known: Iterable[str] = ()) -> list[str]:
    """Credential shapes or known values still present; names only, never values."""
    known = list(known)
    found: list[str] = []
    for name, text in sorted(files.items()):
        if any(pattern.search(text) for pattern in PATTERNS):
            found.append(f"{name}: credential pattern")
        if BEARER.search(text):
            found.append(f"{name}: bearer credential")
        if any(not m.group(2).startswith(REDACTED) for m in KEY_VALUE.finditer(text)):
            found.append(f"{name}: credential assignment")
        if any(m.group(3) != REDACTED for m in URL_CREDENTIALS.finditer(text)):
            found.append(f"{name}: URL credentials")
        if any(form in text for value in known for form in _forms(value)):
            found.append(f"{name}: known secret value")
    return found


def binding(environ: Mapping[str, str]) -> dict[str, str | None]:
    return {
        "release_id": environ.get("CAP_RELEASE_ID") or None,
        "environment_class": environ.get("CAP_ENVIRONMENT_CLASS", "LOCAL"),
        "environment_id": environ.get("CAP_ENVIRONMENT") or None,
        "hardware_profile": environ.get("CAP_HARDWARE_PROFILE") or None,
        "workload_profile": environ.get("CAP_WORKLOAD_PROFILE") or None,
    }


def _git(env: Environment) -> str:
    lines = []
    for label, args in (
        ("HEAD", ["git", "-C", str(env.root), "rev-parse", "HEAD"]),
        ("branch", ["git", "-C", str(env.root), "branch", "--show-current"]),
        ("status --short", ["git", "-C", str(env.root), "status", "--short"]),
    ):
        result = env.run(args, 15.0)
        body = (
            result.stdout if result.ok else f"unavailable: {result.first_error_line()}"
        )
        lines.append(f"## {label}\n{body}\n")
    return "\n".join(lines)


def collect(
    env: Environment, environ: Mapping[str, str], known: Iterable[str] = ()
) -> dict[str, str]:
    records = timing.load(environ)
    registry_file = registry.registry_path(env.root, environ)
    versions = {
        "schema": SCHEMA,
        "mfgctl": __version__,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "registry": str(registry_file),
        "registry_present": registry_file.is_file(),
    }
    payload = {
        "summary": timing.summarize(records),
        "latest": records[-LATEST_RECORDS:],
    }
    files = {
        "doctor.json": render_json(run_doctor(env)),
        "git.txt": _git(env),
        "timings.json": json.dumps(payload, indent=2, ensure_ascii=False),
        "versions.json": json.dumps(versions, indent=2),
    }
    known = list(known)
    return {name: redact(content, known) for name, content in files.items()}


def assemble(
    env: Environment,
    environ: Mapping[str, str],
    now: datetime,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, str]:
    """Collect, redact (patterns + known values), re-scan, then add ``bundle.json``.

    Raises ``BundleLeakError`` (nothing is written) if anything survived.
    """
    start = clock()
    known = known_secrets(environ, credentials_files(environ))
    files = collect(env, environ, known)
    found = leaks(files, known)
    if found:
        raise BundleLeakError(found)
    duration = round(clock() - start, 3)
    manifest = {
        "schema": BUNDLE_SCHEMA,
        "generated_at": now.astimezone(UTC).isoformat(),
        "duration_seconds": duration,
        "threshold_seconds": THRESHOLD_SECONDS,
        "within_threshold": duration <= THRESHOLD_SECONDS,
        "known_secret_values_checked": len(known),
        "leak_scan": "PASS",
        "files": sorted(files),
        "binding": binding(environ),
    }
    files[MANIFEST] = json.dumps(manifest, indent=2, sort_keys=True)
    return files


def measurement(
    files: Mapping[str, str], bundle: Path, total_seconds: float
) -> dict[str, object]:
    """BENCH-DX-001 record for one bundle generation (NFR-DX-008)."""
    manifest = json.loads(files[MANIFEST])
    bound = manifest["binding"]
    missing = [
        k
        for k in ("release_id", "hardware_profile", "workload_profile")
        if not bound[k]
    ]
    return {
        "schema": MEASUREMENT_SCHEMA,
        "benchmark": "BENCH-DX-001",
        "requirement": "NFR-DX-008",
        "metric": "mfgctl diagnose bundle wall time (collect, redact, scan, write)",
        "threshold_seconds": THRESHOLD_SECONDS,
        "observed_seconds": round(total_seconds, 3),
        "within_threshold": total_seconds <= THRESHOLD_SECONDS,
        "leak_scan": manifest["leak_scan"],
        "bundle": bundle.name,
        "bundle_sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
        "generated_at": manifest["generated_at"],
        "binding": bound,
        "binding_complete": not missing,
        "binding_missing": missing,
    }


def write_bundle(files: Mapping[str, str], target_dir: Path, now: datetime) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = target_dir / f"mfgctl-diagnose-{stamp}.tar.gz"
    with tarfile.open(path, "w:gz") as archive:
        for name, content in sorted(files.items()):
            data = content.encode("utf-8")
            info = tarfile.TarInfo(f"mfgctl-diagnose-{stamp}/{name}")
            info.size = len(data)
            info.mtime = int(now.timestamp())
            info.mode = 0o600
            archive.addfile(info, io.BytesIO(data))
    path.chmod(0o600)
    return path


def default_target(environ: Mapping[str, str]) -> Path:
    return timing.state_dir(environ) / "bundles"
