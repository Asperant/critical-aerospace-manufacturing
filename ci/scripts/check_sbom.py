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

Exit status: 0 verified, 1 SBOM missing/incomplete, 2 input unreadable. Only
the standard library is used, so the build job needs no toolchain.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tarfile
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

import check_vulnerabilities as vulnerabilities

ROOT = Path(__file__).resolve().parents[2]

# The dependency lock whose packages each release image must list in its SBOM.
IMAGE_LOCKS: Mapping[str, tuple[str, str]] = {
    "demo-runtime": ("infra/compose/demo-runtime/requirements.lock", "pypi"),
    "mlflow": ("infra/compose/mlflow/requirements.lock", "pypi"),
    "command-center-web": ("services/command-center-web/package-lock.json", "npm"),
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


def verify(
    image: str, documents: Sequence[Mapping[str, Any]], root: Path = ROOT
) -> tuple[list[str], dict[str, Any]]:
    problems: list[str] = []
    if image not in IMAGE_LOCKS:
        raise SbomUnavailable(
            f"{image}: no dependency lock is registered for this image"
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
    lock, kind = IMAGE_LOCKS[image]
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
        f"lock coverage {summary['locked_packages_in_sbom']}/{summary['locked_packages']}"
    )
    for problem in problems:
        print(f"PROBLEM {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
