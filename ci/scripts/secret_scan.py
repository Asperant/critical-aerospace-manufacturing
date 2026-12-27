#!/usr/bin/env python3
"""WP-SEC-005: find secrets in Git history, the working tree and container images.

FR-SEC-006 / NFR-SEC-001 (zero known live secrets in the release and the
publishable Git history). Two kinds of finding:

* ``pattern``: high-confidence credential shapes (private keys, cloud/API
  tokens, literal passwords embedded in URLs, high-entropy values assigned to
  secret-named keys). Reviewed false positives live in
  ``ci/secret_scan_allowlist.json`` keyed by rule, path and a SHA-256
  fingerprint of the match, never by the matched text.
* ``known``: exact occurrences of the live values in a credentials env file
  (``KEY=VALUE``), e.g. the platform state dir's ``credentials.env``. This is
  the direct measure for "zero known live secrets". Only the variable name and
  the location are ever reported.

No matched value is printed. Exit status is 1 when any finding remains.

WP-OBS-005 adds ``--path`` for logs, diagnostic bundles and evidence directories
before they are sealed or shared: regular files, ``.gz`` files and tar archives
(plain or gzip) are read in full; anything unreadable fails closed (exit 2).

Usage::

    secret_scan.py [--history] [--tree] [--image REF ...] [--path P ...]
                   [--known-values FILE]
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import math
import re
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[2]
ALLOWLIST = Path("ci/secret_scan_allowlist.json")
MAX_BYTES = 8 * 1024 * 1024
MIN_KNOWN_LENGTH = 8
IMAGE_APP_ROOT = "app/"
IMAGE_PATTERN_PREFIXES = (IMAGE_APP_ROOT, "usr/share/nginx/html/", "etc/nginx/")


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[bytes]
    group: int = 0
    min_entropy: float = 0.0


RULES: tuple[Rule, ...] = (
    Rule(
        "private-key",
        re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"),
    ),
    Rule("aws-access-key-id", re.compile(rb"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    Rule(
        "github-token",
        re.compile(rb"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})"),
    ),
    Rule("slack-token", re.compile(rb"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    Rule("google-api-key", re.compile(rb"\bAIza[0-9A-Za-z_\-]{35}")),
    Rule("llm-api-key", re.compile(rb"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{32,}")),
    Rule(
        "jwt",
        re.compile(
            rb"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{16,}"
        ),
    ),
    Rule(
        "url-password",
        # scheme://user:password@host with a literal (not ${VAR}/$$VAR/<...>) password
        re.compile(
            rb"\b[a-z][a-z0-9+.-]{1,15}://[A-Za-z0-9._%-]{1,64}:([^\s@/'\"$<{}]{8,})@"
        ),
        group=1,
        min_entropy=3.0,
    ),
    Rule(
        "assigned-secret",
        re.compile(
            rb"(?i)(?:password|passwd|secret|api[_-]?key|access[_-]?key"
            rb"|private[_-]?key|token)[A-Za-z0-9_.-]*[\"']?\s*[:=]\s*[\"']?"
            rb"([A-Za-z0-9+/=_\-.~!#%^*]{16,})"
        ),
        group=1,
        min_entropy=3.5,
    ),
)


@dataclass(frozen=True)
class Finding:
    kind: str  # "pattern" or "known"
    rule: str  # rule name, or the env variable name for known values
    location: str
    fingerprint: str

    def render(self) -> str:
        return f"{self.kind}:{self.rule} at {self.location} (fp {self.fingerprint})"


def fingerprint(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()[:16]


def entropy(value: bytes) -> float:
    if not value:
        return 0.0
    counts = {byte: value.count(byte) for byte in set(value)}
    return -sum(c / len(value) * math.log2(c / len(value)) for c in counts.values())


# Obvious documentation/test placeholders (e.g. AWS's documented example key).
PLACEHOLDER = re.compile(
    rb"(?i)example|synthetic|dummy|fake|placeholder|changeme|not-the|do-not"
    rb"|secret-value|redacted|sample|xxxxxxxx"
)
# A code reference such as ``runtime_password`` or ``secrets.token_urlsafe``.
IDENTIFIER = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\Z")


def _is_noise(rule: Rule, value: bytes) -> bool:
    if PLACEHOLDER.search(value):
        return True
    if rule.min_entropy and entropy(value) < rule.min_entropy:
        return True
    return rule.name == "assigned-secret" and bool(
        IDENTIFIER.match(value) and (b"_" in value or b"." in value)
    )


def scan_patterns(data: bytes, location: str) -> Iterator[Finding]:
    if b"\0" in data[:8192]:
        return
    for rule in RULES:
        for match in rule.pattern.finditer(data):
            value = match.group(rule.group)
            if _is_noise(rule, value):
                continue
            line = data.count(b"\n", 0, match.start()) + 1
            yield Finding(
                "pattern", rule.name, f"{location}:{line}", fingerprint(value)
            )


def load_known_values(path: Path) -> dict[str, list[bytes]]:
    """KEY=VALUE lines; each value is searched raw and URL-encoded."""
    known: dict[str, list[bytes]] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip("'\"")
        if len(value) < MIN_KNOWN_LENGTH:
            continue
        forms = {value.encode(), quote(value, safe="").encode()}
        known[key.strip()] = sorted(forms)
    return known


def scan_known(
    data: bytes, location: str, known: dict[str, list[bytes]]
) -> Iterator[Finding]:
    for key, forms in known.items():
        for form in forms:
            index = data.find(form)
            if index >= 0:
                line = data.count(b"\n", 0, index) + 1
                yield Finding("known", key, f"{location}:{line}", fingerprint(form))
                break


@dataclass(frozen=True)
class AllowEntry:
    rule: str
    path: str
    fingerprint: str


def load_allowlist(root: Path) -> set[AllowEntry]:
    path = root / ALLOWLIST
    if not path.exists():
        return set()
    document = json.loads(path.read_text(encoding="utf-8"))
    entries: set[AllowEntry] = set()
    for item in document.get("entries", []):
        if not str(item.get("reason", "")).strip():
            raise ValueError("every secret-scan allowlist entry needs a reason")
        entries.add(AllowEntry(item["rule"], item["path"], item["fingerprint"]))
    return entries


def repository_path(location: str) -> str:
    """The repository path a finding refers to (blob, tree or image copy)."""
    path = location.rsplit(":", 1)[0]
    if path.startswith("image:") and "!" in path:
        path = path.split("!", 1)[1].removeprefix(IMAGE_APP_ROOT)
    return path.split("@", 1)[-1]


def allowed(finding: Finding, allowlist: set[AllowEntry]) -> bool:
    if finding.kind != "pattern":
        return False  # a known live value is never allowlisted
    path = repository_path(finding.location)
    return AllowEntry(finding.rule, path, finding.fingerprint) in allowlist


def pattern_scope(location: str) -> bool:
    """Pattern rules apply to everything except third-party image content.

    Inside images they cover the image config/manifest and the paths this
    repository builds into them; vendored OS/library files are only searched
    for known live values.
    """
    if not location.startswith("image:"):
        return True
    if "#" in location.split("!", 1)[0]:
        return True
    path = location.split("!", 1)[1]
    return path.startswith(IMAGE_PATTERN_PREFIXES)


def _git(root: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True
    ).stdout


def history_blobs(root: Path, rev: str = "--all") -> Iterator[tuple[str, bytes]]:
    """Every blob reachable from ``rev`` (default: all refs), as ``<blob>@<path>``."""
    paths: dict[str, str] = {}
    for line in _git(root, "rev-list", "--objects", rev).splitlines():
        sha, _, path = line.decode("utf-8", "replace").partition(" ")
        if path and sha not in paths:
            paths[sha] = path
    process = subprocess.Popen(
        ["git", "-C", str(root), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert process.stdin is not None and process.stdout is not None
    try:
        for sha, path in paths.items():
            process.stdin.write(sha.encode() + b"\n")
            process.stdin.flush()
            header = process.stdout.readline().split()
            size = int(header[2]) if len(header) == 3 else 0
            data = process.stdout.read(size) if len(header) == 3 else b""
            process.stdout.read(1)
            if header[1:2] == [b"blob"] and size <= MAX_BYTES:
                yield f"{sha[:12]}@{path}", data
    finally:
        process.stdin.close()
        process.wait()


def tree_files(root: Path) -> Iterator[tuple[str, bytes]]:
    for raw in _git(
        root, "ls-files", "-z", "--cached", "--others", "--exclude-standard"
    ).split(b"\0"):
        if not raw:
            continue
        path = root / raw.decode()
        if path.is_file() and path.stat().st_size <= MAX_BYTES:
            yield raw.decode(), path.read_bytes()


def _tar_files(archive: tarfile.TarFile, prefix: str) -> Iterator[tuple[str, bytes]]:
    for member in archive:
        if not member.isfile() or member.size > MAX_BYTES:
            continue
        handle = archive.extractfile(member)
        if handle is not None:
            yield f"{prefix}{member.name}", handle.read()


GZIP_MAGIC = b"\x1f\x8b"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


class UnscannableLayer(RuntimeError):
    """An image layer in a format this scanner cannot read."""


def archive_files(archive: IO[bytes], reference: str) -> Iterator[tuple[str, bytes]]:
    """Files of an ``docker image save`` archive (OCI or legacy layout).

    Layer files are labelled ``image:ref!path``; the archive's own JSON (image
    config with Env/labels/history, manifests) ``image:ref#name``.
    """
    with tarfile.open(fileobj=archive, mode="r:") as outer:
        for member in outer:
            if not member.isfile():
                continue
            handle: IO[bytes] | None = outer.extractfile(member)
            if handle is None:
                continue
            head = handle.read(512)
            handle.seek(0)
            if head.startswith(GZIP_MAGIC):
                mode = "r:gz"
            elif len(head) == 512 and head[257:262] == b"ustar":
                mode = "r:"
            elif head.startswith(ZSTD_MAGIC):
                # Fail closed: an unreadable layer is never reported as clean.
                raise UnscannableLayer(f"{reference}: zstd layer {member.name}")
            else:
                if member.size <= MAX_BYTES:
                    yield f"image:{reference}#{member.name}", handle.read()
                continue
            with tarfile.open(fileobj=handle, mode=mode) as layer:
                yield from _tar_files(layer, f"image:{reference}!")


def image_files(reference: str) -> Iterator[tuple[str, bytes]]:
    with tempfile.TemporaryFile() as saved:
        subprocess.run(["docker", "image", "save", reference], check=True, stdout=saved)
        saved.seek(0)
        yield from archive_files(saved, reference)


PATH_MAX_BYTES = 256 * 1024 * 1024


def _read_limited(handle: IO[bytes] | gzip.GzipFile, location: str) -> bytes:
    data = handle.read(PATH_MAX_BYTES + 1)
    if len(data) > PATH_MAX_BYTES:
        raise UnscannableLayer(f"{location}: larger than {PATH_MAX_BYTES} bytes")
    return data


def _path_file(path: Path, location: str) -> Iterator[tuple[str, bytes]]:
    with path.open("rb") as handle:
        head = handle.read(512)
        handle.seek(0)
        if head.startswith(GZIP_MAGIC):
            with gzip.open(handle) as inner:
                data = _read_limited(inner, location)
            if len(data) >= 512 and data[257:262] == b"ustar":
                with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
                    yield from _tar_members(archive, f"{location}!")
            else:
                yield location, data
            return
        if len(head) == 512 and head[257:262] == b"ustar":
            with tarfile.open(fileobj=handle, mode="r:") as archive:
                yield from _tar_members(archive, f"{location}!")
            return
        if head.startswith(ZSTD_MAGIC):
            raise UnscannableLayer(f"{location}: zstd-compressed")
        yield location, _read_limited(handle, location)


def _tar_members(archive: tarfile.TarFile, prefix: str) -> Iterator[tuple[str, bytes]]:
    for member in archive:
        if not member.isfile():
            continue
        handle = archive.extractfile(member)
        if handle is not None:
            yield f"{prefix}{member.name}", _read_limited(handle, prefix + member.name)


def path_files(paths: Iterable[Path]) -> Iterator[tuple[str, bytes]]:
    """Every file under the given files/directories, archives expanded."""
    for path in paths:
        if not path.exists():
            raise UnscannableLayer(f"{path}: does not exist")
        files = (
            sorted(p for p in path.rglob("*") if p.is_file())
            if path.is_dir()
            else [path]
        )
        for file in files:
            yield from _path_file(file, str(file))


def scan(
    sources: Iterable[tuple[str, bytes]],
    *,
    patterns: bool,
    known: dict[str, list[bytes]],
    allowlist: set[AllowEntry],
) -> tuple[list[Finding], int]:
    findings: list[Finding] = []
    scanned = 0
    for location, data in sources:
        scanned += 1
        if patterns and pattern_scope(location):
            findings.extend(
                f for f in scan_patterns(data, location) if not allowed(f, allowlist)
            )
        if known:
            findings.extend(scan_known(data, location, known))
    return findings, scanned


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--history", action="store_true", help="every blob in history")
    parser.add_argument(
        "--rev", default="--all", help="history to scan (default: all refs; CI: HEAD)"
    )
    parser.add_argument("--tree", action="store_true", help="tracked + untracked files")
    parser.add_argument("--image", action="append", default=[], help="local image ref")
    parser.add_argument(
        "--path",
        action="append",
        default=[],
        type=Path,
        help="log/bundle/evidence file or directory (archives expanded)",
    )
    parser.add_argument("--known-values", type=Path, help="KEY=VALUE live secrets file")
    parser.add_argument(
        "--no-patterns", action="store_true", help="only search the known values"
    )
    parser.add_argument("--json", type=Path, help="write a redacted summary here")
    args = parser.parse_args(argv)
    if not (args.history or args.tree or args.image or args.path):
        parser.error("choose at least one of --history, --tree, --image, --path")
    root: Path = args.root.resolve()
    known = load_known_values(args.known_values) if args.known_values else {}
    allowlist = load_allowlist(root)
    summary: dict[str, object] = {
        "known_value_names": sorted(known),
        "patterns": not args.no_patterns,
        "allowlist_entries": len(allowlist),
        "sources": {},
    }
    failures: list[Finding] = []
    targets: list[tuple[str, Iterable[tuple[str, bytes]]]] = []
    if args.history:
        targets.append(("history", history_blobs(root, args.rev)))
    if args.tree:
        targets.append(("tree", tree_files(root)))
    for reference in args.image:
        targets.append((f"image:{reference}", image_files(reference)))
    if args.path:
        targets.append(("path", path_files(args.path)))
    for name, source in targets:
        try:
            findings, scanned = scan(
                source, patterns=not args.no_patterns, known=known, allowlist=allowlist
            )
        except (
            UnscannableLayer,
            subprocess.CalledProcessError,
            OSError,
            tarfile.TarError,
        ) as error:
            print(f"secret-scan {name}: UNSCANNABLE ({error})", file=sys.stderr)
            return 2
        failures.extend(findings)
        sources = summary["sources"]
        assert isinstance(sources, dict)
        sources[name] = {
            "files_scanned": scanned,
            "pattern_findings": sum(f.kind == "pattern" for f in findings),
            "known_value_findings": sum(f.kind == "known" for f in findings),
        }
        print(f"secret-scan {name}: {scanned} files, " f"{len(findings)} finding(s)")
    for finding in failures:
        print(f"secret-scan FINDING {finding.render()}", file=sys.stderr)
    summary["findings"] = [finding.render() for finding in failures]
    summary["result"] = "PASS" if not failures else "FAIL"
    if args.json:
        args.json.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
