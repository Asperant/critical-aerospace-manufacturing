#!/usr/bin/env python3
"""WP-CICD-004: verify the SBOM a release image carries (NFR-SEC-002, TEST-SEC-SUPPLYCHAIN).

The release workflow builds every image with a BuildKit SPDX SBOM attestation. This
check reads that attestation back instead of trusting that it was attached:

* ``--oci-archive``: the OCI layout tarball of a dry-run build (pull requests);
* ``--imagetools-json``: ``docker buildx imagetools inspect <ref>@<digest>
  --format '{{ json .SBOM }}'`` of the published image (main).

Every SPDX document found is checked (``spdxVersion`` SPDX-2.x, non-empty
packages), and every third-party package of the image's dependency lock must be
listed in the SBOM at its exact locked version (matched by purl, else by
name/versionInfo). The merged SPDX document and a summary are written out.

With ``--os-report-out`` the OS (deb/apk) packages are also scanned at OSV;
an unmitigated Critical fails (see ``os_vulnerability_report``).

Exit status: 0 verified, 1 SBOM missing/incomplete or an unmitigated OS-layer
Critical, 2 input unreadable or a scan unavailable. Only the standard library
is used, so the build job needs no toolchain.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
import tarfile
import urllib.parse
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import check_vulnerabilities as vulnerabilities

ROOT = Path(__file__).resolve().parents[2]

# The dependency lock whose packages each release image must list in its SBOM.
# None: the image adds no repository-owned dependencies to its pinned upstream base
# (its SBOM must still exist and be valid SPDX; lock coverage is NOT_APPLICABLE).
IMAGE_LOCKS: Mapping[str, tuple[str, str] | None] = {
    "demo-runtime": ("infra/compose/demo-runtime/requirements.lock", "pypi"),
    "ai-intelligence": ("infra/compose/ai-intelligence/requirements.lock", "pypi"),
    "mlflow": ("infra/compose/mlflow/requirements.lock", "pypi"),
    "command-center-web": ("services/command-center-web/package-lock.json", "npm"),
    "ingress": None,  # caddy:2.11.9-alpine pinned by exact tag; only a copied binary is added
}

ATTESTATION = "attestation-manifest"
INTOTO = "application/vnd.in-toto+json"
SPDX_PREDICATE = "https://spdx.dev/Document"
PURL = re.compile(r"^pkg:(?P<type>[a-z]+)/(?P<name>[^@?#]+)@(?P<version>[^?#]+)")


class SbomUnavailable(Exception):
    """The SBOM input could not be read."""


def normalise(kind: str, name: str) -> str:
    name = name.replace("%40", "@")
    return vulnerabilities.normalise("PyPI", name) if kind == "pypi" else name


def lock_packages(text: str, kind: str) -> set[tuple[str, str]]:
    """Third-party (name, version) pairs of a requirements lock or npm lock."""
    parse = (
        vulnerabilities.parse_requirements
        if kind == "pypi"
        else vulnerabilities.parse_npm_lock
    )
    return {(p.name, p.version) for p in parse(text)}


def _spdx_documents(node: Any) -> Iterator[dict[str, Any]]:
    if isinstance(node, dict):
        mapping = cast(dict[str, Any], node)
        if isinstance(mapping.get("spdxVersion"), str):
            yield mapping
            return
        for value in mapping.values():
            yield from _spdx_documents(value)
    elif isinstance(node, list):
        for value in cast(list[Any], node):
            yield from _spdx_documents(value)


def documents_from_imagetools(text: str) -> list[dict[str, Any]]:
    try:
        return list(_spdx_documents(json.loads(text)))
    except json.JSONDecodeError as error:
        raise SbomUnavailable(f"imagetools output is not JSON: {error}") from error


def documents_from_oci_archive(path: Path) -> list[dict[str, Any]]:
    try:
        archive = tarfile.open(path)  # noqa: SIM115 - closed by the `with` below
    except (OSError, tarfile.TarError) as error:
        raise SbomUnavailable(f"{path}: {error}") from error
    with archive:

        def blob(digest: str) -> bytes:
            algorithm, _, hexdigest = digest.partition(":")
            member = archive.extractfile(f"blobs/{algorithm}/{hexdigest}")
            if member is None:
                raise SbomUnavailable(f"{path}: blob {digest} missing")
            data = member.read()
            if hashlib.new(algorithm, data).hexdigest() != hexdigest:
                raise SbomUnavailable(
                    f"{path}: blob {digest} does not match its digest"
                )
            return data

        try:
            index_member = archive.extractfile("index.json")
            if index_member is None:
                raise SbomUnavailable(f"{path}: no index.json")
            pending = list(json.loads(index_member.read()).get("manifests", []))
        except (KeyError, json.JSONDecodeError) as error:
            raise SbomUnavailable(f"{path}: not an OCI layout: {error}") from error
        documents: list[dict[str, Any]] = []
        while pending:
            descriptor = pending.pop()
            content = json.loads(blob(descriptor["digest"]))
            if "manifests" in content:
                pending.extend(content["manifests"])
                continue
            annotations = cast(dict[str, str], descriptor.get("annotations") or {})
            if annotations.get("vnd.docker.reference.type") != ATTESTATION:
                continue
            layer: dict[str, Any]
            for layer in content.get("layers", []):
                layer_annotations = cast(dict[str, str], layer.get("annotations") or {})
                predicate = layer_annotations.get("in-toto.io/predicate-type", "")
                if layer.get("mediaType") == INTOTO and predicate.startswith(
                    SPDX_PREDICATE
                ):
                    statement = json.loads(blob(layer["digest"]))
                    documents.extend(_spdx_documents(statement.get("predicate")))
        return documents


def sbom_packages(documents: Sequence[Mapping[str, Any]]) -> set[tuple[str, str, str]]:
    """(kind, name, version) of every SPDX package; kind is the purl type or ''."""
    found: set[tuple[str, str, str]] = set()
    for document in documents:
        for package in document.get("packages", []):
            name, version = package.get("name"), package.get("versionInfo")
            if isinstance(name, str) and isinstance(version, str):
                found.add(("", name, version))
            for ref in package.get("externalRefs", []):
                match = PURL.match(str(ref.get("referenceLocator", "")))
                if ref.get("referenceType") == "purl" and match:
                    kind = match["type"]
                    found.add(
                        (
                            kind,
                            normalise(
                                kind,
                                match["name"].rsplit("/", 1)[-1]
                                if kind == "pypi"
                                else match["name"],
                            ),
                            match["version"],
                        )
                    )
    return found


def _distro_ecosystem(kind: str, distro: str) -> str | None:
    """OSV ecosystem of a deb/apk purl ``distro`` qualifier (debian-13.1, alpine-3.22.1)."""
    match = re.fullmatch(r"(debian|alpine)-(\d+)(?:\.(\d+))?.*", distro)
    if not match:
        return None
    if kind == "deb" and match[1] == "debian":
        return f"Debian:{match[2]}"
    if kind == "apk" and match[1] == "alpine" and match[3] is not None:
        return f"Alpine:v{match[2]}.{match[3]}"
    return None


def os_packages(
    documents: Sequence[Mapping[str, Any]],
) -> tuple[set[vulnerabilities.Package], list[str]]:
    """OS (deb/apk) packages as OSV queries, keyed by their source package name.

    Returns the mapped packages and the purls whose distribution could not be
    mapped to an OSV ecosystem (reported, never silently dropped).
    """
    mapped: set[vulnerabilities.Package] = set()
    unmapped: set[str] = set()
    for document in documents:
        for package in document.get("packages", []):
            for ref in package.get("externalRefs", []):
                locator = str(ref.get("referenceLocator", ""))
                match = PURL.match(locator)
                if (
                    ref.get("referenceType") != "purl"
                    or not match
                    or match["type"] not in ("deb", "apk")
                ):
                    continue
                qualifiers = dict(
                    urllib.parse.parse_qsl(locator.partition("?")[2].partition("#")[0])
                )
                ecosystem = _distro_ecosystem(
                    match["type"], qualifiers.get("distro", "")
                )
                if ecosystem is None:
                    unmapped.add(locator)
                    continue
                source = qualifiers.get("upstream") or urllib.parse.unquote(
                    match["name"].rsplit("/", 1)[-1]
                )
                mapped.add(
                    vulnerabilities.Package(
                        ecosystem,
                        source.split(" ")[0].split("@")[0],
                        urllib.parse.unquote(match["version"]),
                    )
                )
    return mapped, sorted(unmapped)


DEBIAN_TRACKER = "https://security-tracker.debian.org/tracker/data/json"
# OSV "Debian:<major>" ecosystem -> Debian Security Tracker release codename.
DEBIAN_RELEASES: Mapping[str, str] = {
    "11": "bullseye",
    "12": "bookworm",
    "13": "trixie",
    "14": "forky",
}


def debian_tracker_fetch() -> Mapping[str, Any]:
    """The Debian Security Tracker's public JSON (source package -> CVE -> releases)."""
    data: Any = vulnerabilities.http_fetch(DEBIAN_TRACKER, None)
    if not isinstance(data, dict) or not data:
        raise vulnerabilities.ScanUnavailable(
            "Debian Security Tracker returned no data"
        )
    return cast(dict[str, Any], data)


def debian_triage(
    finding: vulnerabilities.Finding, tracker: Mapping[str, Any]
) -> dict[str, Any] | None:
    """A distribution disposition when Debian rates the CVE ``unimportant`` for the
    image's release (no security impact in Debian; the security team's triage).

    Only Debian findings are triaged, only by the exact source package, CVE and
    release; anything else (other urgencies, not yet assigned, absent) keeps its
    CVSS severity and the repository disposition policy.
    """
    major = finding.ecosystem.partition(":")[2]
    if not finding.ecosystem.startswith("Debian:") or major not in DEBIAN_RELEASES:
        return None
    codename = DEBIAN_RELEASES[major]
    cves = sorted(
        {
            name.removeprefix("DEBIAN-")
            for name in (finding.id, *finding.aliases)
            if name.removeprefix("DEBIAN-").startswith("CVE-")
        }
    )
    package = tracker.get(finding.package)
    if not isinstance(package, dict):
        return None
    for cve in cves:
        entry: Any = cast(dict[str, Any], package).get(cve)
        releases: Any = (
            cast(dict[str, Any], entry).get("releases")
            if isinstance(entry, dict)
            else None
        )
        release: Any = (
            cast(dict[str, Any], releases).get(codename)
            if isinstance(releases, dict)
            else None
        )
        if (
            isinstance(release, dict)
            and cast(dict[str, Any], release).get("urgency") == "unimportant"
        ):
            return {
                "status": "NOT_AFFECTED",
                "source": "debian-security-tracker",
                "justification": f"Debian Security Tracker: {cve} in {finding.package} "
                f"is rated unimportant for {codename} (no security impact in Debian)",
            }
    return None


def os_vulnerability_report(
    image: str,
    documents: Sequence[Mapping[str, Any]],
    fetch: vulnerabilities.Fetch,
    dispositions: Sequence[Mapping[str, Any]] = (),
    tracker: Callable[[], Mapping[str, Any]] = debian_tracker_fetch,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """OSV scan of the image's OS layer, gated on Critical findings (NFR-SEC-002).

    Severity is the CVSS v3 base score of the distribution advisory (see
    ``check_vulnerabilities._severity``). A Debian finding that the Debian
    Security Tracker rates ``unimportant`` for the image's release is recorded
    as a distribution NOT_AFFECTED disposition. Every other CRITICAL needs a
    repository disposition ``NOT_AFFECTED`` or ``MITIGATED`` (the
    ``ci/vulnerability_dispositions.json`` rules); a CRITICAL without one is a
    violation. HIGH and UNKNOWN findings are reported with the number still
    lacking a documented disposition, and never counted as passing. An
    unreachable OSV or tracker is UNAVAILABLE, never clean.
    """
    today = today or dt.datetime.now(dt.UTC).date()
    packages, unmapped = os_packages(documents)
    source = vulnerabilities.LockSource(
        f"sbom:{image}", "sbom", image, vulnerabilities.DEPLOYED
    )
    report: dict[str, Any] = {
        "schema": "cap.os-vulnerability-report/v2",
        "image": image,
        "policy": "CRITICAL_GATED",
        "os_packages": len(packages),
        "unmapped_purls": unmapped,
        "violations": [],
    }
    try:
        hits = vulnerabilities.query_ids(sorted(packages), fetch)
        findings = vulnerabilities.resolve({p: [source] for p in packages}, hits, fetch)
        debian = [f for f in findings if f.ecosystem.startswith("Debian:")]
        triage: Mapping[str, Any] = tracker() if debian else {}
    except vulnerabilities.ScanUnavailable as error:
        report.update(status="UNAVAILABLE", error=str(error), findings=[])
        return report
    for finding in debian:
        finding.disposition = debian_triage(finding, triage)
    critical = [
        f for f in findings if f.severity == "CRITICAL" and f.disposition is None
    ]
    violations, _ = vulnerabilities.apply_policy(critical, dispositions, today)
    critical_violations = [v for v in violations if "(CRITICAL," in v]
    review = [
        f
        for f in findings
        if f.severity in ("HIGH", "UNKNOWN") and f.disposition is None
    ]
    report.update(
        status="SCANNED",
        affected_packages=len({(f.ecosystem, f.package) for f in findings}),
        severity_counts={
            s: sum(1 for f in findings if f.severity == s)
            for s in vulnerabilities.SEVERITIES
        },
        fixable=sum(1 for f in findings if f.fixed),
        critical_unmitigated=len(critical_violations),
        high_or_unknown_without_disposition=len(review),
        violations=critical_violations,
        findings=[
            {
                "id": f.id,
                "aliases": f.aliases,
                "ecosystem": f.ecosystem,
                "package": f.package,
                "version": f.version,
                "severity": f.severity,
                "fixed": f.fixed,
                "disposition": f.disposition,
            }
            for f in findings
        ],
    )
    return report


def verify(
    image: str, documents: Sequence[Mapping[str, Any]], root: Path = ROOT
) -> tuple[list[str], dict[str, Any]]:
    problems: list[str] = []
    if image not in IMAGE_LOCKS:
        raise SbomUnavailable(
            f"{image}: no dependency lock (or explicit None) is registered for this image"
        )
    if not documents:
        problems.append(f"{image}: the image carries no SPDX SBOM document")
    for document in documents:
        if not str(document.get("spdxVersion", "")).startswith("SPDX-2."):
            problems.append(
                f"{image}: unsupported spdxVersion {document.get('spdxVersion')!r}"
            )
        if not document.get("packages"):
            problems.append(f"{image}: an SPDX document lists no packages")
    registered = IMAGE_LOCKS[image]
    if registered is None:
        listed = sbom_packages(documents)
        return problems, {
            "image": image,
            "documents": len(documents),
            "spdx_versions": sorted({str(d.get("spdxVersion")) for d in documents}),
            "packages": len({(n, v) for _, n, v in listed}),
            "lock": None,
            "lock_coverage": "NOT_APPLICABLE",
            "locked_packages": 0,
            "locked_packages_in_sbom": 0,
            "missing": [],
        }
    lock, kind = registered
    try:
        locked = lock_packages((root / lock).read_text(encoding="utf-8"), kind)
    except (OSError, json.JSONDecodeError) as error:
        raise SbomUnavailable(f"{lock}: {error}") from error
    listed = sbom_packages(documents)
    by_name = {
        (normalise(kind, name), version)
        for _, name, version in listed
        if _ in ("", kind)
    }
    missing = sorted(
        f"{name}=={version}"
        for name, version in locked
        if (name, version) not in by_name
    )
    if not locked:
        problems.append(f"{image}: {lock} lists no packages")
    if missing:
        problems.append(
            f"{image}: {len(missing)} locked package(s) absent from the SBOM: {', '.join(missing[:20])}"
        )
    summary = {
        "image": image,
        "documents": len(documents),
        "spdx_versions": sorted({str(d.get("spdxVersion")) for d in documents}),
        "packages": len({(n, v) for _, n, v in listed}),
        "lock": lock,
        "locked_packages": len(locked),
        "locked_packages_in_sbom": len(locked) - len(missing),
        "missing": missing,
    }
    return problems, summary


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", 1)[0])
    parser.add_argument("--image", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--oci-archive", type=Path)
    source.add_argument("--imagetools-json", type=Path)
    parser.add_argument("--spdx-out", type=Path, required=True)
    parser.add_argument("--summary-out", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument(
        "--os-report-out",
        type=Path,
        help="also scan the OS (deb/apk) packages at OSV; an unmitigated Critical fails",
    )
    args = parser.parse_args(argv)
    try:
        if args.oci_archive:
            documents = documents_from_oci_archive(args.oci_archive)
        else:
            documents = documents_from_imagetools(
                args.imagetools_json.read_text(encoding="utf-8")
            )
        problems, summary = verify(args.image, documents, args.root)
    except (SbomUnavailable, OSError) as error:
        print(f"SBOM UNAVAILABLE: {error}", file=sys.stderr)
        return 2
    payload = json.dumps(documents, indent=1, sort_keys=True).encode()
    args.spdx_out.write_bytes(payload)
    summary["sbom_sha256"] = hashlib.sha256(payload).hexdigest()
    args.summary_out.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(
        f"{args.image}: {summary['documents']} SPDX document(s), {summary['packages']} packages, "
        + (
            "lock coverage NOT_APPLICABLE (no repository-owned dependencies)"
            if summary["lock"] is None
            else f"lock coverage {summary['locked_packages_in_sbom']}/{summary['locked_packages']}"
        )
    )
    os_status = 0
    if args.os_report_out:
        try:
            dispositions = vulnerabilities.load_dispositions(
                (args.root / vulnerabilities.DISPOSITIONS).read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as error:
            print(
                f"OS layer UNAVAILABLE: {vulnerabilities.DISPOSITIONS}: {error}",
                file=sys.stderr,
            )
            return 2
        report = os_vulnerability_report(
            args.image, documents, vulnerabilities.http_fetch, dispositions
        )
        args.os_report_out.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        counts = report.get("severity_counts", {})
        print(
            f"{args.image}: OS layer {report['status']} (Critical-gated): "
            f"{report['os_packages']} packages, {len(report['findings'])} findings "
            + ", ".join(f"{s} {n}" for s, n in counts.items())
            + f", {report.get('fixable', 0)} with a fixed version, "
            f"{len(report['unmapped_purls'])} unmapped purls; "
            f"unmitigated Critical {report.get('critical_unmitigated', 'UNKNOWN')}, "
            f"High/Unknown without disposition {report.get('high_or_unknown_without_disposition', 'UNKNOWN')}"
        )
        for violation in report["violations"]:
            print(f"VIOLATION {violation}", file=sys.stderr)
        if report["status"] != "SCANNED":
            os_status = 2
        elif report["violations"]:
            os_status = 1
    for problem in problems:
        print(f"PROBLEM {problem}", file=sys.stderr)
    return max(1 if problems else 0, os_status)


if __name__ == "__main__":
    sys.exit(main())
