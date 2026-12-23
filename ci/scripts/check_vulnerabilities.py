#!/usr/bin/env python3
"""WP-CICD-004: known-vulnerability scan with disposition records (NFR-SEC-002, TEST-SEC-SUPPLYCHAIN).

The inventory is read from the committed lockfiles only (exact versions, no
resolution): the runtime image locks, the web production dependencies and the
uv workspaces. Every lock carries a scope:

* ``deployed`` - installed into a mandatory deployed component image;
* ``not-deployed`` - CI toolchain or an optional/offline profile that no
  deployed image installs.

Each (ecosystem, package, version) is queried at OSV (``/v1/querybatch``) and
every hit is resolved through ``/v1/vulns/{id}``. Aliases are folded into one
finding whose id is the GHSA identifier when one exists. Severity is the
GitHub-reviewed ``database_specific.severity``; without one, the highest CVSS
v3 base score of the record's ``severity`` vectors (FIRST bands); a finding with
neither is ``UNKNOWN`` and treated like HIGH.

Policy for ``deployed`` findings (the release gate of NFR-SEC-002):

* CRITICAL needs a disposition ``NOT_AFFECTED`` or ``MITIGATED``; a CRITICAL
  ``ACCEPTED_RISK`` is an unmitigated Critical and is refused;
* HIGH and UNKNOWN need a disposition (exploitability review) of any status;
* MEDIUM and LOW are reported.

``not-deployed`` findings are reported, never gating. A disposition is valid
only for the exact id (or alias), ecosystem, package and listed versions,
with a justification, owner, ``recorded_on`` and an unexpired ``review_by``.

Exit status: 0 clean, 1 policy violation, 2 OSV or input unavailable (fail
closed: a scan that could not run is never a pass).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]
DISPOSITIONS = "ci/vulnerability_dispositions.json"
SCHEMA = "cap.vulnerability-dispositions/v1"
REPORT_SCHEMA = "cap.vulnerability-scan/v1"
OSV = "https://api.osv.dev/v1"

DEPLOYED = "deployed"
NOT_DEPLOYED = "not-deployed"
SEVERITIES = ("CRITICAL", "HIGH", "UNKNOWN", "MEDIUM", "LOW")
STATUSES = ("NOT_AFFECTED", "MITIGATED", "ACCEPTED_RISK")
NEEDS_DISPOSITION = ("CRITICAL", "HIGH", "UNKNOWN")


@dataclass(frozen=True)
class LockSource:
    path: str
    kind: str  # requirements | uv | npm
    component: str
    scope: str


SOURCES = (
    LockSource(
        "infra/compose/demo-runtime/requirements.lock",
        "requirements",
        "demo-runtime",
        DEPLOYED,
    ),
    LockSource(
        "infra/compose/mlflow/requirements.lock", "requirements", "mlflow", DEPLOYED
    ),
    LockSource(
        "services/command-center-web/package-lock.json",
        "npm",
        "command-center-web",
        DEPLOYED,
    ),
    LockSource("ci/uv.lock", "uv", "ci-toolchain", NOT_DEPLOYED),
    LockSource(
        "services/ai-intelligence/uv.lock", "uv", "ai-intelligence", NOT_DEPLOYED
    ),
)


@dataclass(frozen=True, order=True)
class Package:
    ecosystem: str
    name: str
    version: str


class ScanUnavailable(Exception):
    """OSV or a lockfile could not be read; the scan fails closed."""


def normalise(ecosystem: str, name: str) -> str:
    if ecosystem == "PyPI":
        return name.lower().replace("_", "-").replace(".", "-")
    return name


def parse_requirements(text: str) -> set[Package]:
    found: set[Package] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "--")) or "==" not in line:
            continue
        spec = line.split(";", 1)[0].split()[0].rstrip("\\")
        name, _, version = spec.partition("==")
        name = name.split("[", 1)[0]
        found.add(Package("PyPI", normalise("PyPI", name), version.strip()))
    return found


def parse_uv_lock(text: str) -> set[Package]:
    data = tomllib.loads(text)
    found: set[Package] = set()
    for entry in data.get("package", []):
        source = entry.get("source", {})
        if "registry" not in source or "version" not in entry:
            continue  # in-repo editable/path/virtual packages are not third-party
        found.add(Package("PyPI", normalise("PyPI", entry["name"]), entry["version"]))
    return found


def parse_npm_lock(text: str) -> set[Package]:
    data = json.loads(text)
    found: set[Package] = set()
    for key, entry in data.get("packages", {}).items():
        if not key or entry.get("link") or entry.get("dev") or entry.get("devOptional"):
            continue  # root, workspace links and dev-only packages are not shipped
        name = entry.get("name") or key.rsplit("node_modules/", 1)[-1]
        found.add(Package("npm", name, entry["version"]))
    return found


PARSERS: Mapping[str, Callable[[str], set[Package]]] = {
    "requirements": parse_requirements,
    "uv": parse_uv_lock,
    "npm": parse_npm_lock,
}


def inventory(
    root: Path, sources: Sequence[LockSource] = SOURCES
) -> dict[Package, list[LockSource]]:
    located: dict[Package, list[LockSource]] = {}
    for source in sources:
        path = root / source.path
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            raise ScanUnavailable(f"{source.path}: {error}") from error
        for package in PARSERS[source.kind](text):
            located.setdefault(package, []).append(source)
    return located


Fetch = Callable[[str, "dict[str, Any] | None"], Any]


def http_fetch(url: str, body: dict[str, Any] | None) -> Any:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url,
        data=data,
        method="GET" if body is None else "POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "cap-ci-vulnerability-scan",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - fixed https endpoint
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise ScanUnavailable(f"OSV unavailable: {url}: {error}") from error


def query_ids(
    packages: Sequence[Package], fetch: Fetch, batch: int = 500
) -> dict[Package, set[str]]:
    hits: dict[Package, set[str]] = {}
    for start in range(0, len(packages), batch):
        chunk = packages[start : start + batch]
        queries = [
            {
                "package": {"ecosystem": p.ecosystem, "name": p.name},
                "version": p.version,
            }
            for p in chunk
        ]
        pending = list(range(len(chunk)))
        tokens: dict[int, str] = {}
        while pending:
            body = {
                "queries": [
                    dict(
                        queries[i], **({"page_token": tokens[i]} if i in tokens else {})
                    )
                    for i in pending
                ]
            }
            response = fetch(f"{OSV}/querybatch", body)
            results: Any = (
                cast(dict[str, Any], response).get("results")
                if isinstance(response, dict)
                else None
            )
            if not isinstance(results, list) or len(cast(list[Any], results)) != len(
                pending
            ):
                raise ScanUnavailable("OSV querybatch returned a malformed response")
            following: list[int] = []
            result: dict[str, Any]
            for index, result in zip(
                pending, cast(list[dict[str, Any]], results), strict=True
            ):
                vulns = cast(list[dict[str, Any]], result.get("vulns") or [])
                for vuln in vulns:
                    hits.setdefault(chunk[index], set()).add(str(vuln["id"]))
                if result.get("next_page_token"):
                    tokens[index] = result["next_page_token"]
                    following.append(index)
            pending = following
    return hits


@dataclass
class Finding:
    id: str
    aliases: list[str]
    ecosystem: str
    package: str
    version: str
    severity: str
    summary: str
    fixed: list[str]
    components: list[str]
    scope: str
    disposition: dict[str, Any] | None = None
    problems: list[str] = field(default_factory=list)


_CVSS3 = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "CIA": {"H": 0.56, "L": 0.22, "N": 0.0},
}


def _roundup(value: float, v30: bool) -> float:
    """CVSS round-up to one decimal (3.1 uses the integer-exact variant)."""
    if v30:
        return math.ceil(value * 10) / 10
    scaled = round(value * 100000)
    return (
        scaled / 100000.0
        if scaled % 10000 == 0
        else (math.floor(scaled / 10000) + 1) / 10.0
    )


def cvss3_base_score(vector: str) -> float | None:
    """Base score of a CVSS v3.0/v3.1 vector (FIRST specification), None if malformed."""
    parts = vector.split("/")
    if parts[0] not in ("CVSS:3.0", "CVSS:3.1"):
        return None
    try:
        metrics = dict(part.split(":", 1) for part in parts[1:])
        scope = metrics["S"]
        privileges = {
            "N": 0.85,
            "L": 0.62 if scope == "U" else 0.68,
            "H": 0.27 if scope == "U" else 0.5,
        }[metrics["PR"]]
        isc = 1 - (
            (1 - _CVSS3["CIA"][metrics["C"]])
            * (1 - _CVSS3["CIA"][metrics["I"]])
            * (1 - _CVSS3["CIA"][metrics["A"]])
        )
        exploitability = (
            8.22
            * _CVSS3["AV"][metrics["AV"]]
            * _CVSS3["AC"][metrics["AC"]]
            * privileges
            * _CVSS3["UI"][metrics["UI"]]
        )
    except (KeyError, ValueError):
        return None
    if scope == "U":
        impact = 6.42 * isc
    elif scope == "C":
        impact = 7.52 * (isc - 0.029) - 3.25 * (isc - 0.02) ** 15
    else:
        return None
    if impact <= 0:
        return 0.0
    total = (
        impact + exploitability if scope == "U" else 1.08 * (impact + exploitability)
    )
    return _roundup(min(total, 10.0), parts[0] == "CVSS:3.0")


def cvss_band(score: float) -> str:
    """FIRST qualitative rating; None (0.0) is reported as LOW."""
    if score >= 9.0:
        return "CRITICAL"
    if score >= 7.0:
        return "HIGH"
    if score >= 4.0:
        return "MEDIUM"
    return "LOW"


def _severity(document: Mapping[str, Any]) -> str:
    """GitHub-reviewed severity; else the highest CVSS v3 base score; else UNKNOWN.

    Distribution advisories (DEBIAN-*, ALPINE-*) carry no database_specific
    severity but do carry the CVE's CVSS v3 vector.
    """
    specific = cast(Mapping[str, Any], document.get("database_specific") or {})
    raw = str(specific.get("severity", "")).upper()
    if raw in ("CRITICAL", "HIGH", "MODERATE", "MEDIUM", "LOW"):
        return {"MODERATE": "MEDIUM"}.get(raw, raw)
    scores = [
        score
        for entry in cast(list[Mapping[str, Any]], document.get("severity") or [])
        if str(entry.get("type", "")).startswith("CVSS_V3")
        and (score := cvss3_base_score(str(entry.get("score", "")))) is not None
    ]
    return cvss_band(max(scores)) if scores else "UNKNOWN"


def _fixed(document: Mapping[str, Any], package: Package) -> list[str]:
    fixed: set[str] = set()
    for affected in document.get("affected", []):
        identity = affected.get("package", {})
        if (
            identity.get("ecosystem") != package.ecosystem
            or normalise(package.ecosystem, identity.get("name", "")) != package.name
        ):
            continue
        for ranged in affected.get("ranges", []):
            fixed.update(
                event["fixed"] for event in ranged.get("events", []) if "fixed" in event
            )
    return sorted(fixed)


def resolve(
    located: Mapping[Package, list[LockSource]],
    hits: Mapping[Package, set[str]],
    fetch: Fetch,
) -> list[Finding]:
    documents: dict[str, Mapping[str, Any]] = {}

    def document(vuln_id: str) -> Mapping[str, Any]:
        if vuln_id not in documents:
            fetched: Any = fetch(f"{OSV}/vulns/{vuln_id}", None)
            if (
                not isinstance(fetched, dict)
                or cast(dict[str, Any], fetched).get("id") != vuln_id
            ):
                raise ScanUnavailable(f"OSV returned a malformed record for {vuln_id}")
            documents[vuln_id] = cast(dict[str, Any], fetched)
        return documents[vuln_id]

    findings: list[Finding] = []
    for package in sorted(hits):
        groups: list[set[str]] = []
        for vuln_id in sorted(hits[package]):
            names = {vuln_id, *document(vuln_id).get("aliases", [])}
            merged = [g for g in groups if g & names]
            for group in merged:
                groups.remove(group)
                names |= group
            groups.append(names)
        for names in groups:
            ghsa = sorted(n for n in names if n.startswith("GHSA-"))
            reported = sorted(names & hits[package])
            primary = ghsa[0] if ghsa else reported[0]
            record = document(primary)
            severity = _severity(record)
            fixed: set[str] = set()
            for name in reported:
                fixed.update(_fixed(document(name), package))
            sources = located[package]
            findings.append(
                Finding(
                    id=primary,
                    aliases=sorted(names - {primary}),
                    ecosystem=package.ecosystem,
                    package=package.name,
                    version=package.version,
                    severity=severity,
                    summary=str(record.get("summary", ""))[:200],
                    fixed=sorted(fixed),
                    components=sorted({s.component for s in sources}),
                    scope=DEPLOYED
                    if any(s.scope == DEPLOYED for s in sources)
                    else NOT_DEPLOYED,
                )
            )
    return findings


def load_dispositions(text: str) -> list[dict[str, Any]]:
    data: Any = json.loads(text)
    if (
        not isinstance(data, dict)
        or cast(dict[str, Any], data).get("schema") != SCHEMA
        or not isinstance(cast(dict[str, Any], data).get("dispositions"), list)
    ):
        raise ValueError(
            f"disposition file must be {{'schema': '{SCHEMA}', 'dispositions': [...]}}"
        )
    return cast(list[dict[str, Any]], data["dispositions"])


def disposition_problems(entry: Mapping[str, Any], today: dt.date) -> list[str]:
    problems: list[str] = []
    for key in (
        "id",
        "ecosystem",
        "package",
        "status",
        "justification",
        "owner",
        "recorded_on",
        "review_by",
    ):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            problems.append(f"missing {key}")
    versions: Any = entry.get("versions")
    if (
        not isinstance(versions, list)
        or not versions
        or not all(isinstance(v, str) for v in cast(list[Any], versions))
    ):
        problems.append("versions must be a non-empty list of exact versions")
    if entry.get("status") not in STATUSES:
        problems.append(f"status must be one of {', '.join(STATUSES)}")
    for key in ("recorded_on", "review_by"):
        try:
            dt.date.fromisoformat(str(entry.get(key)))
        except ValueError:
            problems.append(f"{key} must be an ISO date")
    if not problems and dt.date.fromisoformat(entry["review_by"]) < today:
        problems.append(f"review_by {entry['review_by']} has expired")
    return problems


def apply_policy(
    findings: Iterable[Finding],
    dispositions: Sequence[Mapping[str, Any]],
    today: dt.date,
) -> tuple[list[str], list[str]]:
    """Attach dispositions; return (violations, warnings)."""
    violations: list[str] = []
    used: set[int] = set()
    for finding in findings:
        names = {finding.id, *finding.aliases}
        for index, entry in enumerate(dispositions):
            if (
                entry.get("id") in names
                and entry.get("ecosystem") == finding.ecosystem
                and normalise(finding.ecosystem, str(entry.get("package", "")))
                == finding.package
                and finding.version in (entry.get("versions") or [])
            ):
                finding.disposition = dict(entry)
                finding.problems = disposition_problems(entry, today)
                used.add(index)
                break
        if finding.scope != DEPLOYED or finding.severity not in NEEDS_DISPOSITION:
            continue
        label = f"{finding.id} {finding.ecosystem}:{finding.package}=={finding.version} ({finding.severity}, {', '.join(finding.components)})"
        if finding.disposition is None:
            fix = f"; fixed in {', '.join(finding.fixed)}" if finding.fixed else ""
            violations.append(f"{label}: no disposition{fix}")
        elif finding.problems:
            violations.append(
                f"{label}: invalid disposition: {'; '.join(finding.problems)}"
            )
        elif (
            finding.severity == "CRITICAL"
            and finding.disposition["status"] == "ACCEPTED_RISK"
        ):
            violations.append(
                f"{label}: a Critical cannot be ACCEPTED_RISK (NFR-SEC-002 requires zero unmitigated)"
            )
    warnings = [
        f"disposition {entry.get('id')} {entry.get('package')} matches no current finding"
        for index, entry in enumerate(dispositions)
        if index not in used
    ]
    return violations, warnings


def scan(
    root: Path, fetch: Fetch, today: dt.date
) -> tuple[list[Finding], list[str], list[str]]:
    located = inventory(root)
    hits = query_ids(sorted(located), fetch)
    findings = resolve(located, hits, fetch)
    try:
        dispositions = load_dispositions(
            (root / DISPOSITIONS).read_text(encoding="utf-8")
        )
    except (OSError, ValueError) as error:
        raise ScanUnavailable(f"{DISPOSITIONS}: {error}") from error
    violations, warnings = apply_policy(findings, dispositions, today)
    return findings, violations, warnings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", 1)[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--report", type=Path, help="write the full scan as JSON")
    args = parser.parse_args(argv)
    today = dt.datetime.now(dt.UTC).date()
    try:
        findings, violations, warnings = scan(args.root, http_fetch, today)
    except ScanUnavailable as error:
        print(f"vulnerability scan UNAVAILABLE (fail closed): {error}", file=sys.stderr)
        return 2
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(
            json.dumps(
                {
                    "schema": REPORT_SCHEMA,
                    "scanned_on": today.isoformat(),
                    "sources": [asdict(s) for s in SOURCES],
                    "findings": [asdict(f) for f in findings],
                    "violations": violations,
                    "warnings": warnings,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
    for scope in (DEPLOYED, NOT_DEPLOYED):
        counts = {
            s: sum(1 for f in findings if f.scope == scope and f.severity == s)
            for s in SEVERITIES
        }
        print(f"{scope}: " + ", ".join(f"{s} {n}" for s, n in counts.items()))
    for finding in sorted(
        findings, key=lambda f: (f.scope, SEVERITIES.index(f.severity), f.package)
    ):
        if finding.severity in NEEDS_DISPOSITION:
            status = (
                finding.disposition["status"]
                if finding.disposition
                else "UNDISPOSITIONED"
            )
            print(
                f"  [{finding.scope}] {finding.severity} {finding.id} {finding.package}=={finding.version} -> {status}"
            )
    for warning in warnings:
        print(f"warning: {warning}")
    for violation in violations:
        print(f"VIOLATION: {violation}", file=sys.stderr)
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
