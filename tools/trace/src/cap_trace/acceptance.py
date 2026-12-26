"""AcceptanceCoverageReport and ReleaseAcceptanceRecord generation (WP-GOV-003).

Both artefacts are derived from the trace registry and the sealed evidence
bundles only (01 Item 83 #110/#129, DOD-REL-12): nothing is assembled by hand
and no count is typed in. The same registry, evidence and release manifest
always produce byte-identical files (no wall clock, sorted output).

Evidence applicability (FR-GOV-006, FR-GOV-010, NFR-GOV-004/005/006)
--------------------------------------------------------------------
An evidence bundle counts for a requirement only when the registry records
`REQ EVIDENCED_BY EVID-…` *and* the bundle's manifest carries an `acceptance`
block with a result for that requirement. The block binds the result to its
context:

    "acceptance": {
      "release_id": "REL-…",            # ReleaseManifest the run exercised
      "environment_class": "CI|DEV|INTEGRATION|EVALUATION|DEMO|PUBLIC_REPRO",
      "environment_id": "…",
      "evidence_level": "EV-L1…EV-L5",
      "boundary_mode": "REAL|FIXTURE_ALLOWED",
      "hardware_profile": "…",          # required for hardware-bound NFRs
      "workload_profile": "…",          # required for load-bound NFRs
      "results": {
        "<REQ-ID>": {
          "verification": ["<VERIFIED_BY asset>", …],
          "verdict": "PASS|FAIL",       # C3 may omit it (characterization)
          "measurement": {"metric": "…", "observed": "…", "unit": "…"}
        }
      }
    }

A result is CURRENT only if every bundle artifact still matches its recorded
SHA-256, the release is the target release, and environment, evidence level,
boundary mode and (for NFRs) metric, observation, HardwareProfile and
WorkloadProfile satisfy the requirement's acceptance and measurement record.
A valid result for another release is STALE. Anything missing is UNKNOWN and
never counts as PASS.

Requirement status
------------------
* FAILED: a CURRENT result says FAIL (for S2 this is a miss).
* VERIFIED: every declared VERIFIED_BY asset and every environment class named
  by the acceptance record is covered by CURRENT PASS results.
* STALE: no CURRENT result, but a STALE one exists.
* UNVERIFIED: anything else, with the reasons.
* C3: CHARACTERIZED when a CURRENT result carries a measurement.

The release record is binary (PRODUCT_PASS / PRODUCT_FAIL): every F0, F1, R1,
H0 and A1 requirement must be VERIFIED and nothing may fail. Statuses are
reported per class and per requirement; no field averages or weights unrelated
quality attributes into one score (NFR-GOV-010), and `forbid_composite_score`
refuses any artefact that tries.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

COVERAGE_SCHEMA = "cap.acceptance-coverage-report/v1"
RECORD_SCHEMA = "cap.release-acceptance-record/v1"
BUNDLE_SCHEMA = "cap.evidence-bundle/v1"
COVERAGE_FILE = "acceptance_coverage_report.json"
RECORD_FILE = "release_acceptance_record.json"
EVIDENCE_ID = re.compile(r"^EVID-[A-Z0-9-]+$")
ENVIRONMENTS = ("DEV", "CI", "INTEGRATION", "EVALUATION", "DEMO", "PUBLIC_REPRO")
LEVELS = ("EV-L1", "EV-L2", "EV-L3", "EV-L4", "EV-L5")
GATED = ("F0", "F1", "R1", "H0", "A1")
NFR_CLASSES = ("H0", "A1", "S2", "C3")
# NFR-GOV-010: no artefact key may express an aggregate of quality attributes.
COMPOSITE = re.compile(
    r"(^|_)(score|average|avg|mean|weighted|composite|overall_quality|quality_index)"
    r"($|_)",
    re.IGNORECASE,
)


class AcceptanceError(ValueError):
    """An input cannot be used without guessing; nothing is generated."""


def forbid_composite_score(value: Any, path: str = "$") -> None:
    """Refuse any key that would hide NFR failures in one aggregate score."""
    if isinstance(value, dict):
        for key, item in cast(dict[str, Any], value).items():
            if COMPOSITE.search(str(key)):
                raise AcceptanceError(
                    f"{path}.{key}: composite quality scores are prohibited (NFR-GOV-010)"
                )
            forbid_composite_score(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(cast(list[Any], value)):
            forbid_composite_score(item, f"{path}[{index}]")


def _required_environments(acceptance: dict[str, Any]) -> list[str]:
    raw = str(acceptance.get("env") or "")
    names = [part.strip() for part in raw.split("+") if part.strip()]
    unknown = [name for name in names if name not in ENVIRONMENTS]
    if not names or unknown:
        raise AcceptanceError(f"unrecognised acceptance environment {raw!r}")
    return names


def _bound(text: object) -> bool:
    """A measurement dimension is binding unless the registry says N/A."""
    return isinstance(text, str) and bool(text.strip()) and not text.startswith("N/A")


@dataclass
class Bundle:
    evidence_id: str
    path: str
    manifest: dict[str, Any]
    integrity: list[str] = field(default_factory=list)


REVISION_FIELDS = (
    "technical_closure_merge_sha",
    "source_main_sha",
    "source_revision",
    "tested_revision_sha",
    "technical_closure_sha",
)
SHA = re.compile(r"^[0-9a-f]{40}$")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _digest_at(root: Path, revision: str, path: str) -> str | None:
    """SHA-256 of a file as committed at `revision` (None if not readable)."""
    try:
        blob = subprocess.run(
            ["git", "-C", str(root), "show", f"{revision}:{path}"],
            check=True,
            capture_output=True,
            timeout=20,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return hashlib.sha256(blob).hexdigest()


def _seal_commit(root: Path, manifest_path: Path) -> str | None:
    """The commit that added the bundle manifest (the bundle's seal)."""
    try:
        out = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "log",
                "--diff-filter=A",
                "--format=%H",
                "-1",
                "--",
                manifest_path.relative_to(root).as_posix(),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return out if SHA.match(out) else None


def _sealed_revisions(
    root: Path, manifest_path: Path, manifest: dict[str, Any]
) -> list[str]:
    revisions = [
        str(manifest[name])
        for name in REVISION_FIELDS
        if isinstance(manifest.get(name), str) and SHA.match(str(manifest[name]))
    ]
    seal = _seal_commit(root, manifest_path)
    return revisions + ([seal] if seal else [])


def load_bundles(root: Path, evidence_root: Path) -> dict[str, Bundle]:
    """Every `EVID-*/manifest.json` below `evidence_root`, integrity-checked."""
    bundles: dict[str, Bundle] = {}
    if not evidence_root.is_dir():
        return bundles
    for manifest_path in sorted(evidence_root.rglob("manifest.json")):
        directory = manifest_path.parent
        if not EVIDENCE_ID.match(directory.name):
            continue
        try:
            manifest = json.loads(manifest_path.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            manifest, problems = {}, [f"manifest unreadable ({type(exc).__name__})"]
        else:
            problems = []
        if not isinstance(manifest, dict):
            manifest, problems = {}, ["manifest is not an object"]
        manifest = cast(dict[str, Any], manifest)
        if manifest and manifest.get("evidence_id") != directory.name:
            problems.append("evidence_id does not name its directory")
        artifacts = manifest.get("artifacts")
        if manifest and (not isinstance(artifacts, list) or not artifacts):
            problems.append("no sealed artifact list")
        revisions: list[str] | None = None
        for artifact in cast(list[Any], artifacts or []):
            if not isinstance(artifact, dict):
                problems.append("artifact entry is not an object")
                continue
            entry = cast(dict[str, Any], artifact)
            name = str(entry.get("path", ""))
            target = root / name
            expected = entry.get("sha256")
            if name and target.is_file() and _digest(target) == expected:
                continue
            # A sealed bundle may pin source files as they were at its revision;
            # later edits do not break its integrity, only its currency.
            if revisions is None:
                revisions = _sealed_revisions(root, manifest_path, manifest)
            if name and any(
                _digest_at(root, revision, name) == expected for revision in revisions
            ):
                continue
            problems.append(
                f"artifact missing: {name}"
                if not name or not target.is_file()
                else f"artifact digest mismatch: {name}"
            )
        relative = directory.relative_to(root).as_posix()
        if directory.name in bundles:
            problems.append(
                f"duplicate evidence id also at {bundles[directory.name].path}"
            )
        bundles[directory.name] = Bundle(directory.name, relative, manifest, problems)
    return bundles


def _assess(
    requirement: str,
    node: dict[str, Any],
    bundle: Bundle | None,
    evidence_id: str,
    release_id: str | None,
) -> dict[str, Any]:
    """Applicability of one EVIDENCED_BY bundle to one requirement."""
    reasons: list[str] = []
    row: dict[str, Any] = {"evidence_id": evidence_id, "state": "UNKNOWN"}
    if bundle is None:
        row["reasons"] = ["evidence bundle not found"]
        return row
    row["path"] = bundle.path
    if bundle.integrity:
        row.update(state="INVALID", reasons=list(bundle.integrity))
        return row
    binding = bundle.manifest.get("acceptance")
    if not isinstance(binding, dict):
        row["reasons"] = [
            "manifest has no acceptance binding (release/environment/results)"
        ]
        return row
    binding = cast(dict[str, Any], binding)
    results = binding.get("results")
    result = (
        cast(dict[str, Any], results).get(requirement)
        if isinstance(results, dict)
        else None
    )
    if not isinstance(result, dict):
        row["reasons"] = ["bundle records no result for this requirement"]
        return row
    result = cast(dict[str, Any], result)
    meta = cast(dict[str, Any], node.get("meta", {}))
    acceptance = cast(dict[str, Any], node.get("acceptance", {}))
    measurement = cast(dict[str, Any], node.get("measurement") or {})
    klass = str(meta.get("class"))
    environment = binding.get("environment_class")
    row.update(
        release_id=binding.get("release_id"),
        environment_class=environment,
        verification=sorted(
            str(v) for v in cast(list[Any], result.get("verification") or [])
        ),
        verdict=result.get("verdict"),
    )
    if environment not in ENVIRONMENTS:
        reasons.append("environment_class missing or unknown")
    if not binding.get("environment_id"):
        reasons.append("environment_id missing")
    level = binding.get("evidence_level")
    target_level = acceptance.get("evidence_target")
    if level not in LEVELS:
        reasons.append("evidence_level missing or unknown")
    elif target_level in LEVELS and LEVELS.index(level) < LEVELS.index(target_level):
        reasons.append(f"evidence level {level} below target {target_level}")
    if (
        acceptance.get("boundary_mode_final") == "REAL"
        and binding.get("boundary_mode") != "REAL"
    ):
        reasons.append("REAL boundary required")
    verdict = result.get("verdict")
    if verdict not in ("PASS", "FAIL") and not (klass == "C3" and verdict is None):
        reasons.append("verdict missing (UNKNOWN is never PASS)")
    if klass in NFR_CLASSES:
        observed = cast(dict[str, Any], result.get("measurement") or {})
        if not observed.get("metric") or observed.get("observed") in (None, ""):
            reasons.append("measurement metric/observation missing (NFR-GOV-004)")
        elif (
            measurement.get("metric")
            and observed.get("metric") != measurement["metric"]
        ):
            reasons.append("measured metric differs from the registry metric")
        if _bound(measurement.get("hardware")) and not binding.get("hardware_profile"):
            reasons.append(
                "HardwareProfile missing for a hardware-bound result (NFR-GOV-005)"
            )
        if _bound(measurement.get("workload")) and not binding.get("workload_profile"):
            reasons.append(
                "WorkloadProfile missing for a load-bound result (NFR-GOV-006)"
            )
        row["measurement"] = {
            key: observed.get(key)
            for key in ("metric", "observed", "unit")
            if key in observed
        }
    if reasons:
        row["reasons"] = reasons
        return row
    if release_id is None:
        row["reasons"] = ["no target release: nothing can be CURRENT"]
        return row
    if binding.get("release_id") != release_id:
        row.update(
            state="STALE", reasons=[f"bound to release {binding.get('release_id')}"]
        )
        return row
    row["state"] = "CURRENT"
    return row


def _status(
    node: dict[str, Any], verified_by: list[str], rows: list[dict[str, Any]]
) -> tuple[str, list[str]]:
    klass = str(cast(dict[str, Any], node["meta"])["class"])
    current = [row for row in rows if row["state"] == "CURRENT"]
    if any(row.get("verdict") == "FAIL" for row in current):
        return ("MISSED" if klass == "S2" else "FAILED"), []
    if klass == "C3":
        if any(row.get("measurement") for row in current):
            return "CHARACTERIZED", []
        return "NOT_CHARACTERIZED", ["no CURRENT characterization measurement"]
    passing = [row for row in current if row.get("verdict") == "PASS"]
    gaps: list[str] = []
    covered = {asset for row in passing for asset in row.get("verification", [])}
    missing_assets = sorted(set(verified_by) - covered)
    if missing_assets:
        gaps.append("verification not passed: " + ", ".join(missing_assets))
    environments = _required_environments(cast(dict[str, Any], node["acceptance"]))
    seen = {row.get("environment_class") for row in passing}
    missing_env = [env for env in environments if env not in seen]
    if missing_env:
        gaps.append("environment not evidenced: " + ", ".join(missing_env))
    if not verified_by:
        gaps.append("no declared verification method")
    if not gaps:
        return "VERIFIED", []
    if any(row["state"] == "STALE" for row in rows) and not current:
        return "STALE", gaps
    return "UNVERIFIED", gaps


def coverage_report(
    root: Path,
    registry: dict[str, Any],
    registry_sha256: str,
    evidence_root: Path,
    release: dict[str, Any] | None,
) -> dict[str, Any]:
    nodes = cast(dict[str, dict[str, Any]], registry.get("requirements", {}))
    targets: dict[tuple[str, str], list[str]] = defaultdict(list)
    for edge in cast(list[dict[str, str]], registry.get("edges", [])):
        targets[(edge["from"], edge["relation"])].append(edge["to"])
    bundles = load_bundles(root, evidence_root)
    release_id = cast(str, release["release_id"]) if release else None
    requirements: list[dict[str, Any]] = []
    for requirement in sorted(nodes):
        node = nodes[requirement]
        meta = cast(dict[str, Any], node["meta"])
        verified_by = sorted(set(targets[(requirement, "VERIFIED_BY")]))
        rows = [
            _assess(requirement, node, bundles.get(evidence), evidence, release_id)
            for evidence in sorted(set(targets[(requirement, "EVIDENCED_BY")]))
        ]
        status, gaps = _status(node, verified_by, rows)
        entry: dict[str, Any] = {
            "requirement_id": requirement,
            "class": meta["class"],
            "owner": meta["owner"],
            "status": status,
            "verified_by": verified_by,
            "evidence": rows,
        }
        if gaps:
            entry["gaps"] = gaps
        if meta["class"] in NFR_CLASSES and not cast(
            dict[str, Any], node.get("measurement") or {}
        ).get("metric"):
            entry.setdefault("gaps", []).append(
                "registry declares no metric/measurement context (NFR-GOV-004)"
            )
        claims = sorted(set(targets[(requirement, "SUPPORTS_CLAIM")]))
        if claims:
            entry["claims"] = claims
        requirements.append(entry)

    def ids(predicate: Callable[[dict[str, Any]], bool]) -> list[str]:
        return [r["requirement_id"] for r in requirements if predicate(r)]

    def klass(name: str, *statuses: str) -> list[str]:
        return ids(lambda r: r["class"] == name and r["status"] in statuses)

    evidence_by_release: dict[str, list[str]] = defaultdict(list)
    stale: set[str] = set()
    for entry in requirements:
        for row in entry["evidence"]:
            if row["state"] in ("CURRENT", "STALE") and row.get("release_id"):
                evidence_by_release[str(row["release_id"])].append(row["evidence_id"])
            if row["state"] == "STALE":
                stale.add(row["evidence_id"])
    report: dict[str, Any] = {
        "schema": COVERAGE_SCHEMA,
        "registry": {
            "path": "traceability/trace_edges.yaml",
            "sha256": registry_sha256,
        },
        "rtm_baseline": registry.get("seeded_from"),
        "release": (
            {
                "release_id": release_id,
                "source": release.get("source"),
            }
            if release
            else None
        ),
        "questions": {
            "verified_f0_f1": klass("F0", "VERIFIED") + klass("F1", "VERIFIED"),
            "failed_f0_f1": klass("F0", "FAILED") + klass("F1", "FAILED"),
            "failed_h0_a1": klass("H0", "FAILED") + klass("A1", "FAILED"),
            "missed_s2": klass("S2", "MISSED"),
            "characterized_c3": klass("C3", "CHARACTERIZED"),
            "evidence_by_release": {
                key: sorted(set(value))
                for key, value in sorted(evidence_by_release.items())
            },
            "stale_evidence": sorted(stale),
            "lacking_evidence": ids(
                lambda r: not any(
                    row["state"] in ("CURRENT", "STALE") for row in r["evidence"]
                )
            ),
            "claims_on_failed_or_stale": sorted(
                f"{r['requirement_id']} -> {claim}"
                for r in requirements
                if r["status"] in ("FAILED", "MISSED", "STALE")
                for claim in r.get("claims", [])
            ),
        },
        "status_counts": {
            name: {
                status: sum(
                    1
                    for r in requirements
                    if r["class"] == name and r["status"] == status
                )
                for status in sorted(
                    {r["status"] for r in requirements if r["class"] == name}
                )
            }
            for name in ("F0", "F1", "R1", "H0", "A1", "S2", "C3")
        },
        "requirements": requirements,
    }
    forbid_composite_score(report)
    return report


def release_record(report: dict[str, Any], report_sha256: str) -> dict[str, Any]:
    requirements = cast(list[dict[str, Any]], report["requirements"])

    def of(name: str) -> list[dict[str, Any]]:
        return [r for r in requirements if r["class"] == name]

    def class_status(name: str) -> str:
        rows = of(name)
        if any(r["status"] == "FAILED" for r in rows):
            return "FAIL"
        return (
            "PASS"
            if rows and all(r["status"] == "VERIFIED" for r in rows)
            else "INCOMPLETE"
        )

    blocking = sorted(
        r["requirement_id"]
        for r in requirements
        if r["class"] in GATED and r["status"] != "VERIFIED"
    )
    sealed = sorted(
        {
            row["evidence_id"]
            for r in requirements
            for row in r["evidence"]
            if row["state"] == "CURRENT"
        }
    )
    release = cast(dict[str, Any] | None, report["release"])
    record: dict[str, Any] = {
        "schema": RECORD_SCHEMA,
        "release_manifest_ref": release["release_id"] if release else None,
        "rtm_baseline_ref": report["rtm_baseline"],
        "coverage_report_sha256": report_sha256,
        "verified_f0_count": sum(1 for r in of("F0") if r["status"] == "VERIFIED"),
        "active_f0_count": len(of("F0")),
        "verified_f1_count": sum(1 for r in of("F1") if r["status"] == "VERIFIED"),
        "active_f1_count": len(of("F1")),
        "verified_r1_count": sum(1 for r in of("R1") if r["status"] == "VERIFIED"),
        "active_r1_count": len(of("R1")),
        "h0_status": class_status("H0"),
        "a1_status": class_status("A1"),
        "s2_misses": [r["requirement_id"] for r in of("S2") if r["status"] == "MISSED"],
        "c3_measured": [
            r["requirement_id"] for r in of("C3") if r["status"] == "CHARACTERIZED"
        ],
        "blocking_failures": blocking,
        "evidence_seal_ref": {
            "evidence_ids": sealed,
            "sha256": hashlib.sha256("\n".join(sealed).encode()).hexdigest(),
        },
        # Binary and derived only: never averaged, never typed in (01 #129).
        "acceptance_status": (
            "PRODUCT_PASS" if release is not None and not blocking else "PRODUCT_FAIL"
        ),
    }
    forbid_composite_score(record)
    return record


def render(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def generate(
    root: Path,
    registry_path: Path,
    evidence_root: Path,
    release_manifest: Path | None,
) -> dict[str, str]:
    """Both artefacts as {file name: text}; deterministic for identical inputs."""
    import yaml

    raw = registry_path.read_bytes()
    registry = yaml.safe_load(raw)
    if not isinstance(registry, dict) or "requirements" not in registry:
        raise AcceptanceError(f"{registry_path}: not a trace registry")
    release: dict[str, Any] | None = None
    if release_manifest is not None:
        loaded: Any = json.loads(release_manifest.read_text("utf-8"))
        if not isinstance(loaded, dict):
            raise AcceptanceError(f"{release_manifest}: not a cap.release-manifest/v1")
        release = cast(dict[str, Any], loaded)
        if release.get("schema") != "cap.release-manifest/v1" or not release.get(
            "release_id"
        ):
            raise AcceptanceError(f"{release_manifest}: not a cap.release-manifest/v1")
    report = coverage_report(
        root,
        cast(dict[str, Any], registry),
        hashlib.sha256(raw).hexdigest(),
        evidence_root,
        release,
    )
    report_text = render(report)
    record = release_record(report, hashlib.sha256(report_text.encode()).hexdigest())
    return {COVERAGE_FILE: report_text, RECORD_FILE: render(record)}
