#!/usr/bin/env python3
"""Backup automation and integrity verification (WP-DR-001).

FR-PLAT-008, NFR-REC-001 (RPO <= 24 h), NFR-REC-006 (every DR-critical backup
artifact checksum-verified), NFR-REC-010 (every restore drill records its backup
source, target release, EnvironmentID, timestamps and validation result).

02 recovery classes: RC-A canonical mutable state (every PostgreSQL database of the
platform cluster) and RC-B critical immutable artifacts (the ``cap-artifacts-rc-b``
bucket) are backed up; RC-C is rebuilt from canonical sources (WP-DR-003) and RC-D
is never backed up. Roles and secrets are not in a BackupSet: ``stack.sh`` recreates
roles from the per-environment credential store (RESTORE/ROTATE/REISSUE, 02).

Commands (stdlib + the artifact store client; values never reach argv or logs):

* ``create``  one BackupSet: each database dumped with ``pg_dump -Fc`` under an
  exported snapshot whose exact per-table row counts and schema-version tables are
  recorded from that same snapshot; every RC-B object downloaded and checked
  against its recorded SHA-256; ``SHA256SUMS`` and ``backup-set.json``
  (``cap.backup-set/v1``) written last.
* ``verify``  recompute every checksum and list every dump with ``pg_restore``;
  writes ``verification-<ts>.json``. Job success is not backup validity.
* ``offhost`` copy a verified set to ``CAP_BACKUP_OFFHOST`` (a path on another
  device, or ``host:path`` over SSH), re-verify the copy there and record its
  duration. A target on the backup's own device is refused (DR-INV-01).
* ``drill-pg`` restore one database dump into an isolated, named PostgreSQL
  container and compare row counts and schema versions with the snapshot; writes
  a ``cap.restore-drill/v1`` record (NFR-REC-010) and removes the container.
* ``status``  age of the newest verified BackupSet against RPO <= 24 h.
* ``scheduled`` the daily systemd run: create + verify, off-host copy when
  ``CAP_BACKUP_OFFHOST`` is set (a warning otherwise), prune, RPO status.
* ``prune``   rolling retention: the last 7 daily sets plus the newest set of each
  of the last 4 ISO weeks; MILESTONE sets are never pruned.

Exit 0 on PASS, 1 on a violation or failed verification, 2 when something cannot
be read (UNKNOWN is never PASS).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

SCHEMA = "cap.backup-set/v1"
VERIFY_SCHEMA = "cap.backup-verification/v1"
OFFHOST_SCHEMA = "cap.backup-offhost/v1"
DRILL_SCHEMA = "cap.restore-drill/v1"
RPO = dt.timedelta(hours=24)
PG_CONTAINER = "cap-platform-postgres-1"
PG_IMAGE = "postgres:18.6-alpine"
RC_B_BUCKET = "cap-artifacts-rc-b"
CHECKSUM_META = "x-amz-meta-cap-sha256"
DEFAULT_ROOT = Path.home() / ".local/state/cap-platform/backups/sets"
RELEASE_RECORDS = Path(
    os.environ.get("CAP_RELEASE_STATE_DIR", Path.home() / ".local/state/cap-release")
)
SET_ID = re.compile(r"^BKS-\d{8}T\d{6}Z-[0-9a-f]{8}$")
SAFE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/=-]*$")
VERSION_TABLES = (
    "alembic_version",
    "schema_migration",
    "schema_version",
    "consumer_schema_migration",
)
DRILL_REQUIRED = (
    "drill_id",
    "backup_source",
    "target_release",
    "environment_id",
    "started_at",
    "ended_at",
    "validation_result",
)

# Exact row counts of every user table, evaluated inside the caller's transaction,
# so they describe the same snapshot the dump was taken from.
COUNTS_SQL = (
    "SELECT coalesce(json_object_agg(n.nspname || '.' || c.relname, "
    "(xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', "
    "n.nspname, c.relname), false, true, '')))[1]::text::bigint "
    "ORDER BY n.nspname, c.relname), '{}') "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relkind IN ('r', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema') "
    "AND n.nspname NOT LIKE 'pg_toast%';"
)
VERSIONS_SQL = (
    "SELECT coalesce(json_object_agg(t.table_schema || '.' || t.table_name, "
    "(xpath('/row/v/text()', query_to_xml(format("
    "'SELECT md5(coalesce(string_agg(r::text, chr(10) ORDER BY r::text), %L)) AS v FROM %I.%I r', "
    "'', t.table_schema, t.table_name), false, true, '')))[1]::text "
    "ORDER BY t.table_schema, t.table_name), '{}') "
    "FROM information_schema.tables t WHERE t.table_name IN ("
    + ", ".join(f"'{name}'" for name in VERSION_TABLES)
    + ") AND t.table_schema NOT IN ('pg_catalog', 'information_schema');"
)
DATABASES_SQL = (
    "SELECT datname FROM pg_database WHERE NOT datistemplate AND datallowconn "
    "AND datname <> 'postgres' ORDER BY datname;"
)


class Unreadable(Exception):
    """Input that cannot be read or trusted: exit 2, never a pass."""


class BackupFailed(Exception):
    """The backup or its verification found a real mismatch: exit 1."""


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def stamp(moment: dt.datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_stamp(value: str) -> dt.datetime:
    return dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, value: object) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", "utf-8")
    tmp.chmod(0o600)
    tmp.replace(path)


def read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise Unreadable(f"{path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise Unreadable(f"{path.name}: not a JSON object")
    return cast(dict[str, Any], data)


# --- PostgreSQL ---------------------------------------------------------------


class Postgres(Protocol):
    def databases(self) -> list[str]: ...

    def dump(self, database: str, out: Path) -> tuple[dict[str, int], dict[str, str]]:
        """Dump ``database`` to ``out``; return (row counts, schema versions) of
        the exact snapshot the dump was taken from."""
        ...

    def list_dump(self, dump: Path) -> int:
        """Number of TOC entries ``pg_restore --list`` reads from the dump."""
        ...


def _psql(container: str, database: str) -> list[str]:
    # Credentials expand only inside the container; nothing secret is in argv.
    return [
        "docker",
        "exec",
        "-i",
        container,
        "sh",
        "-c",
        'exec psql -X -q -A -t -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$1"',
        "cap-backup",
        database,
    ]


@dataclass
class DockerPostgres:
    container: str = PG_CONTAINER

    def query(self, database: str, sql: str) -> str:
        done = subprocess.run(
            _psql(self.container, database),
            input=sql,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if done.returncode:
            raise Unreadable(f"psql on {database} failed (exit {done.returncode})")
        return done.stdout.strip()

    def databases(self) -> list[str]:
        names = [n for n in self.query("postgres", DATABASES_SQL).splitlines() if n]
        if not names:
            raise Unreadable("the cluster lists no database")
        return names

    def dump(self, database: str, out: Path) -> tuple[dict[str, int], dict[str, str]]:
        session = subprocess.Popen(
            _psql(self.container, database),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        assert session.stdin is not None and session.stdout is not None
        try:
            session.stdin.write(
                "BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY;\n"
                "SELECT pg_export_snapshot();\n"
            )
            session.stdin.flush()
            snapshot = session.stdout.readline().strip()
            if not re.fullmatch(r"[0-9A-F]+-[0-9A-F]+-\d+", snapshot):
                raise Unreadable(f"{database}: no exported snapshot")
            with out.open("wb") as target:
                os.fchmod(target.fileno(), 0o600)
                dumped = subprocess.run(
                    [
                        "docker",
                        "exec",
                        self.container,
                        "sh",
                        "-c",
                        'exec pg_dump -Fc -U "$POSTGRES_USER" --snapshot="$2" -d "$1"',
                        "cap-backup",
                        database,
                        snapshot,
                    ],
                    stdout=target,
                    stderr=subprocess.DEVNULL,
                    timeout=3600,
                    check=False,
                )
            if dumped.returncode:
                raise BackupFailed(
                    f"pg_dump of {database} failed (exit {dumped.returncode})"
                )
            session.stdin.write(COUNTS_SQL + "\n" + VERSIONS_SQL + "\nCOMMIT;\n")
            session.stdin.flush()
            counts = json.loads(session.stdout.readline())
            versions = json.loads(session.stdout.readline())
        finally:
            session.stdin.close()
            session.wait(timeout=60)
        return {str(k): int(v) for k, v in counts.items()}, {
            str(k): str(v) for k, v in versions.items()
        }

    def list_dump(self, dump: Path) -> int:
        with dump.open("rb") as source:
            done = subprocess.run(
                ["docker", "exec", "-i", self.container, "pg_restore", "--list"],
                stdin=source,
                capture_output=True,
                timeout=600,
                check=False,
            )
        if done.returncode:
            raise BackupFailed(f"{dump.name}: pg_restore cannot read the archive")
        return sum(
            1
            for line in done.stdout.decode("utf-8", "replace").splitlines()
            if line and not line.startswith(";")
        )


# --- Objects ------------------------------------------------------------------


class ObjectSource(Protocol):
    def keys(self, bucket: str) -> list[str]: ...

    def fetch(self, bucket: str, key: str) -> tuple[bytes, str | None]:
        """Object bytes and the SHA-256 recorded with it at upload."""
        ...


@dataclass
class S3Objects:
    env: Mapping[str, str]

    def _client(self) -> Any:
        from cap_artifacts.store import (  # type: ignore[import-not-found]
            S3Client,
            StoreConfig,
        )

        return S3Client(StoreConfig.from_env(self.env, role="writer"))

    def keys(self, bucket: str) -> list[str]:
        client = self._client()
        try:
            return sorted(client.list_keys(bucket, ""))
        except Exception as exc:  # noqa: BLE001 - store errors carry no secret
            raise Unreadable(f"cannot list {bucket}: {type(exc).__name__}") from exc
        finally:
            client.close()

    def fetch(self, bucket: str, key: str) -> tuple[bytes, str | None]:
        client = self._client()
        try:
            head = client.head_object(bucket, key) or {}
            return client.get_object(bucket, key), head.get(CHECKSUM_META)
        except Exception as exc:  # noqa: BLE001
            raise Unreadable(
                f"cannot read {bucket}/{key}: {type(exc).__name__}"
            ) from exc
        finally:
            client.close()


# --- BackupSet ----------------------------------------------------------------


@dataclass
class Context:
    environment_id: str
    environment_class: str
    release_id: str | None
    release_source: str
    git_sha: str | None


def deployment_context(
    environment_id: str | None, release_id: str | None, source: Path | None
) -> Context:
    """Release/Environment identity: explicit arguments win; otherwise the newest
    SUCCEEDED deployment record. A missing identity stays null and is reported."""
    record: dict[str, Any] = {}
    records = RELEASE_RECORDS / "records"
    if records.is_dir():
        for path in sorted(records.glob("*.json"), reverse=True):
            try:
                candidate = read_json(path)
            except Unreadable:
                continue
            if candidate.get("result") == "SUCCEEDED":
                record = candidate
                break
    environment = cast(dict[str, Any], record.get("environment") or {})
    git_sha: str | None = None
    if source is not None:
        done = subprocess.run(
            ["git", "-C", str(source), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        git_sha = done.stdout.strip() if done.returncode == 0 else None
    recorded = cast(str | None, record.get("release_id"))
    chosen, origin = release_id, "argument"
    if chosen is None and recorded:
        # REL-<commit12>-<run>: the record only names the running stack when the
        # stack's own checkout is that commit; otherwise the identity is unknown.
        commit = recorded.split("-")[1] if recorded.count("-") >= 2 else ""
        if git_sha is not None and commit and git_sha.startswith(commit):
            chosen, origin = recorded, "deployment-record"
        elif git_sha is None:
            chosen, origin = None, f"unknown: no --source to confirm {recorded}"
        else:
            chosen, origin = (
                None,
                (
                    f"unknown: stack source {git_sha[:12]} is not deployed release {recorded}"
                ),
            )
    elif chosen is None:
        origin = "unknown: no deployment record"
    return Context(
        environment_id=environment_id or str(environment.get("id") or "integration"),
        environment_class=str(environment.get("class") or "INTEGRATION"),
        release_id=chosen,
        release_source=origin,
        git_sha=git_sha,
    )


@dataclass
class CreateResult:
    path: Path
    manifest: dict[str, Any]
    problems: list[str] = field(default_factory=list)


def _safe_object_path(root: Path, key: str) -> Path:
    if not SAFE_KEY.match(key) or ".." in key.split("/"):
        raise Unreadable(f"refusing object key {key!r}")
    return root / key


def create_backup_set(
    root: Path,
    pg: Postgres,
    objects: ObjectSource | None,
    context: Context,
    *,
    kind: str = "DAILY",
    clock: Callable[[], dt.datetime] = now,
) -> CreateResult:
    if kind not in {"DAILY", "MILESTONE"}:
        raise Unreadable(f"backup kind {kind!r} is not DAILY or MILESTONE")
    started = clock()
    set_id = f"BKS-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    work = root / (set_id + ".partial")
    work.mkdir(mode=0o700)
    (work / "postgres").mkdir(mode=0o700)
    problems: list[str] = []
    databases: list[dict[str, Any]] = []
    for name in pg.databases():
        dump = work / "postgres" / f"{name}.dump"
        counts, versions = pg.dump(name, dump)
        dump.chmod(0o600)  # owner-only whatever the dumper or umask did
        databases.append(
            {
                "database": name,
                "file": f"postgres/{name}.dump",
                "bytes": dump.stat().st_size,
                "row_counts": counts,
                "schema_versions": versions,
            }
        )
    object_entries: list[dict[str, Any]] = []
    object_state = "NOT_REQUESTED"
    if objects is not None:
        (work / "objects").mkdir(mode=0o700)
        for key in objects.keys(RC_B_BUCKET):
            data, recorded = objects.fetch(RC_B_BUCKET, key)
            actual = hashlib.sha256(data).hexdigest()
            if recorded is None:
                problems.append(
                    f"{RC_B_BUCKET}/{key}: no recorded SHA-256 to verify against"
                )
            elif recorded != actual:
                problems.append(
                    f"{RC_B_BUCKET}/{key}: bytes do not match the recorded SHA-256"
                )
            target = _safe_object_path(work / "objects" / RC_B_BUCKET, key)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            target.write_bytes(data)
            target.chmod(0o600)
            object_entries.append(
                {
                    "bucket": RC_B_BUCKET,
                    "key": key,
                    "file": str(target.relative_to(work)),
                    "bytes": len(data),
                    "sha256": actual,
                    "recorded_sha256": recorded,
                }
            )
        object_state = "COPIED"
    files = sorted(p for p in work.rglob("*") if p.is_file())
    checksums = {str(p.relative_to(work)): sha256_file(p) for p in files}
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "backup_set_id": set_id,
        "environment_id": context.environment_id,
        "environment_class": context.environment_class,
        "created_at": stamp(started),
        "completed_at": stamp(clock()),
        "release_manifest_id": context.release_id,
        "release_manifest_source": context.release_source,
        "git_sha": context.git_sha,
        "host": socket.gethostname(),
        "backup_class": ["RC-A", "RC-B"] if objects is not None else ["RC-A"],
        "kind": kind,
        "retention_class": "MILESTONE" if kind == "MILESTONE" else "ROLLING",
        "included_components": [
            "postgres:" + ",".join(d["database"] for d in databases),
            *([f"objects:{RC_B_BUCKET}"] if objects is not None else []),
        ],
        "excluded": {
            "RC-C": "rebuilt from canonical sources (WP-DR-003)",
            "RC-D": "never backed up",
            "roles_and_secrets": "recreated or rotated by stack.sh from the credential store",
        },
        "db_backups": databases,
        "object_backup": {"state": object_state, "objects": object_entries},
        "source_backup_ref": context.git_sha,
        # SHA256SUMS covers every payload file and this manifest itself.
        "checksums": {
            "algorithm": "sha256",
            "file": "SHA256SUMS",
            "entries": len(checksums) + 1,
        },
        "encryption_state": "NONE",
        # The manifest is immutable; later states are separate, appended records.
        "off_host_state": {"at_creation": "NOT_COPIED", "records": "offhost-*.json"},
        "verification_state": {
            "at_creation": "UNVERIFIED",
            "records": "verification-*.json",
        },
        "creation_problems": problems,
    }
    write_json(work / "backup-set.json", manifest)
    checksums["backup-set.json"] = sha256_file(work / "backup-set.json")
    sums = "".join(f"{digest}  {name}\n" for name, digest in sorted(checksums.items()))
    (work / "SHA256SUMS").write_text(sums, "utf-8")
    (work / "SHA256SUMS").chmod(0o600)
    final = root / set_id
    work.rename(final)
    return CreateResult(final, manifest, problems)


def load_set(path: Path) -> dict[str, Any]:
    manifest = read_json(path / "backup-set.json")
    if manifest.get("schema") != SCHEMA or not SET_ID.match(
        str(manifest.get("backup_set_id"))
    ):
        raise Unreadable(f"{path.name}: not a {SCHEMA} BackupSet")
    if manifest["backup_set_id"] != path.name:
        raise Unreadable(f"{path.name}: directory name and BackupSetID differ")
    return manifest


def read_sums(path: Path) -> dict[str, str]:
    try:
        lines = (path / "SHA256SUMS").read_text("utf-8").splitlines()
    except OSError as exc:
        raise Unreadable(f"{path.name}: SHA256SUMS unreadable") from exc
    sums: dict[str, str] = {}
    for line in lines:
        match = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not match:
            raise Unreadable(f"{path.name}: malformed SHA256SUMS line")
        sums[match.group(2)] = match.group(1)
    return sums


def checksum_problems(path: Path) -> tuple[int, list[str]]:
    """Every listed file present with its digest, and no unlisted payload file."""
    sums = read_sums(path)
    problems: list[str] = []
    for name, expected in sorted(sums.items()):
        target = path / name
        if not target.is_file():
            problems.append(f"{name}: missing")
        elif sha256_file(target) != expected:
            problems.append(f"{name}: checksum mismatch")
    if "backup-set.json" not in sums:
        problems.append("backup-set.json: manifest not covered by SHA256SUMS")
    # Only the appended state records may be unlisted.
    appended = re.compile(r"^(verification|offhost)-\d{8}T\d{6}Z\.json$")
    for extra in sorted(
        str(p.relative_to(path)) for p in path.rglob("*") if p.is_file()
    ):
        if extra not in sums and extra != "SHA256SUMS" and not appended.match(extra):
            problems.append(f"{extra}: not covered by SHA256SUMS")
    return len(sums), problems


def verify_backup_set(
    path: Path, pg: Postgres, *, clock: Callable[[], dt.datetime] = now
) -> dict[str, Any]:
    manifest = load_set(path)
    started = clock()
    verified, problems = checksum_problems(path)
    for entry in manifest.get("object_backup", {}).get("objects", []):
        if entry.get("recorded_sha256") != entry.get("sha256"):
            problems.append(
                f"{entry.get('key')}: object did not match its recorded SHA-256"
            )
    toc: dict[str, int] = {}
    for entry in manifest.get("db_backups", []):
        dump = path / str(entry["file"])
        if dump.is_file():
            try:
                toc[str(entry["database"])] = pg.list_dump(dump)
            except BackupFailed as exc:  # a damaged archive is a FAIL, not a crash
                problems.append(str(exc))
                continue
            # A database that held no user table when it was dumped (for example the
            # Oracle store before evaluation tooling creates its schema) may list no
            # entries; a database whose snapshot recorded tables may not.
            if toc[str(entry["database"])] == 0 and entry.get("row_counts"):
                problems.append(f"{entry['file']}: archive lists no entries")
    if not manifest.get("db_backups"):
        problems.append("BackupSet holds no database dump (RC-A cannot be unbacked-up)")
    problems += [str(p) for p in manifest.get("creation_problems", [])]
    record = {
        "schema": VERIFY_SCHEMA,
        "backup_set_id": manifest["backup_set_id"],
        "verified_at": stamp(started),
        "files_verified": verified,
        "pg_restore_toc_entries": toc,
        "problems": problems,
        "result": "PASS" if not problems else "FAIL",
    }
    write_json(path / f"verification-{started.strftime('%Y%m%dT%H%M%SZ')}.json", record)
    return record


def latest_verification(path: Path) -> dict[str, Any] | None:
    records = sorted(path.glob("verification-*.json"))
    return read_json(records[-1]) if records else None


# --- Off-host copy -------------------------------------------------------------


def _device(path: Path) -> int:
    probe = path
    while not probe.exists():
        probe = probe.parent
    return probe.stat().st_dev


def offhost_copy(
    path: Path,
    target: str,
    *,
    runner: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] | None = None,
    clock: Callable[[], dt.datetime] = now,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    manifest = load_set(path)
    verification = latest_verification(path)
    if verification is None or verification.get("result") != "PASS":
        raise BackupFailed("only a verified BackupSet may be copied off-host")
    run = runner or (
        lambda argv: subprocess.run(
            list(argv), capture_output=True, text=True, check=False
        )
    )
    remote = re.fullmatch(r"([A-Za-z0-9._@-]+):(/.+)", target)
    started, clock_start = clock(), monotonic()
    if remote:
        host, base = remote.group(1), remote.group(2).rstrip("/")
        dest = f"{base}/{manifest['backup_set_id']}"
        copied = run(
            [
                "rsync",
                "-a",
                "--chmod=Du=rwx,Dgo=,Fu=rw,Fgo=",
                f"{path}/",
                f"{host}:{dest}/",
            ]
        )
        if copied.returncode:
            raise BackupFailed(f"rsync to {host} failed (exit {copied.returncode})")
        checked = run(
            [
                "ssh",
                host,
                "cd " + _sh_quote(dest) + " && sha256sum --quiet -c SHA256SUMS",
            ]
        )
        problems = (
            [] if checked.returncode == 0 else ["off-host copy failed sha256sum -c"]
        )
        location = f"{host}:{dest}"
    else:
        base_path = Path(target).expanduser().resolve()
        if _device(base_path) == _device(path):
            raise BackupFailed(
                f"{base_path} is on the backup's own device: a same-host copy is not DR (DR-INV-01)"
            )
        dest_path = base_path / manifest["backup_set_id"]
        if dest_path.exists():
            raise BackupFailed(
                f"{dest_path} already exists; a copy is never overwritten"
            )
        shutil.copytree(path, dest_path)
        _, problems = checksum_problems(dest_path)
        location = str(dest_path)
    elapsed = round(monotonic() - clock_start, 3)
    record = {
        "schema": OFFHOST_SCHEMA,
        "backup_set_id": manifest["backup_set_id"],
        "target": location,
        "started_at": stamp(started),
        "duration_s": elapsed,
        "verified_at_target": not problems,
        "problems": problems,
        "result": "PASS" if not problems else "FAIL",
    }
    write_json(path / f"offhost-{started.strftime('%Y%m%dT%H%M%SZ')}.json", record)
    return record


def _sh_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


# --- Restore drill -------------------------------------------------------------


def drill_problems(record: Mapping[str, Any]) -> list[str]:
    """NFR-REC-010: a drill record missing a mandatory field is not a drill record."""
    problems = [
        f"missing {name}" for name in DRILL_REQUIRED if record.get(name) in (None, "")
    ]
    if record.get("schema") != DRILL_SCHEMA:
        problems.append(f"schema is not {DRILL_SCHEMA}")
    source = record.get("backup_source")
    if isinstance(source, dict):
        for key in ("backup_set_id", "location"):
            if not cast(dict[str, Any], source).get(key):
                problems.append(f"missing backup_source.{key}")
    elif source not in (None, ""):
        problems.append("backup_source is not an object")
    if record.get("validation_result") not in (None, "", "PASS", "FAIL"):
        problems.append("validation_result is not PASS or FAIL")
    for name in ("started_at", "ended_at"):
        value = record.get(name)
        if isinstance(value, str) and value:
            try:
                parse_stamp(value)
            except ValueError:
                problems.append(f"{name} is not an RFC 3339 UTC timestamp")
    return problems


class Scratch(Protocol):
    def restore(
        self, dump: Path, database: str
    ) -> tuple[dict[str, int], dict[str, str]]:
        """Restore into an isolated database; return its row counts and versions."""
        ...


@dataclass
class DockerScratch:
    image: str = PG_IMAGE
    name: str = field(
        default_factory=lambda: f"cap-restore-drill-{uuid.uuid4().hex[:8]}"
    )

    def _run(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
        return subprocess.run(argv, check=False, **kwargs)

    def restore(
        self, dump: Path, database: str
    ) -> tuple[dict[str, int], dict[str, str]]:
        password = secrets.token_urlsafe(24)
        env = {**os.environ, "POSTGRES_PASSWORD": password}
        started = self._run(
            [
                "docker",
                "run",
                "-d",
                "--name",
                self.name,
                "--network",
                "none",
                "-e",
                "POSTGRES_PASSWORD",
                "-e",
                "POSTGRES_USER=drill",
                self.image,
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        if started.returncode:
            raise Unreadable(
                f"cannot start the drill container (exit {started.returncode})"
            )
        try:
            for _ in range(60):
                ready = self._run(
                    [
                        "docker",
                        "exec",
                        self.name,
                        "pg_isready",
                        "-U",
                        "drill",
                        "-d",
                        "postgres",
                    ],
                    capture_output=True,
                )
                if ready.returncode == 0:
                    break
                time.sleep(1)
            else:
                raise Unreadable("drill PostgreSQL never became ready")
            time.sleep(2)  # the image restarts once after its init scripts
            for _ in range(30):
                if (
                    self._run(
                        [
                            "docker",
                            "exec",
                            self.name,
                            "psql",
                            "-U",
                            "drill",
                            "-d",
                            "postgres",
                            "-c",
                            "select 1",
                        ],
                        capture_output=True,
                    ).returncode
                    == 0
                ):
                    break
                time.sleep(1)
            self._run(
                ["docker", "exec", self.name, "createdb", "-U", "drill", database],
                capture_output=True,
            )
            with dump.open("rb") as source:
                restored = self._run(
                    [
                        "docker",
                        "exec",
                        "-i",
                        self.name,
                        "pg_restore",
                        "-U",
                        "drill",
                        "-d",
                        database,
                        "--no-owner",
                        "--no-privileges",
                        "--exit-on-error",
                    ],
                    stdin=source,
                    capture_output=True,
                )
            if restored.returncode:
                raise BackupFailed(
                    f"pg_restore into the drill database failed (exit {restored.returncode})"
                )
            scratch = DockerPostgres(self.name)
            query = _drill_query(scratch, database)
            counts = json.loads(query(COUNTS_SQL))
            versions = json.loads(query(VERSIONS_SQL))
            return {str(k): int(v) for k, v in counts.items()}, {
                str(k): str(v) for k, v in versions.items()
            }
        finally:
            self._run(["docker", "rm", "-f", self.name], capture_output=True)


def _drill_query(scratch: DockerPostgres, database: str) -> Callable[[str], str]:
    def query(sql: str) -> str:
        done = subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                scratch.container,
                "psql",
                "-X",
                "-q",
                "-A",
                "-t",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "drill",
                "-d",
                database,
            ],
            input=sql,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        if done.returncode:
            raise Unreadable(f"drill query on {database} failed")
        return done.stdout.strip()

    return query


def drill_pg(
    path: Path,
    database: str,
    scratch: Scratch,
    *,
    target_release: str | None,
    environment_id: str,
    out_dir: Path,
    clock: Callable[[], dt.datetime] = now,
) -> dict[str, Any]:
    manifest = load_set(path)
    entries = [e for e in manifest["db_backups"] if e["database"] == database]
    if len(entries) != 1:
        raise Unreadable(f"{database}: not in {manifest['backup_set_id']}")
    entry = entries[0]
    dump = path / str(entry["file"])
    expected_digest = read_sums(path).get(str(entry["file"]))
    started = clock()
    checks: list[dict[str, Any]] = []
    actual_digest = sha256_file(dump) if dump.is_file() else None
    checks.append(
        {
            "check": "dump checksum matches SHA256SUMS",
            "result": "PASS"
            if actual_digest and actual_digest == expected_digest
            else "FAIL",
        }
    )
    counts: dict[str, int] = {}
    versions: dict[str, str] = {}
    error: str | None = None
    if checks[0]["result"] == "PASS":
        try:
            counts, versions = scratch.restore(dump, database)
        except (BackupFailed, Unreadable) as exc:
            error = str(exc)
    checks.append(
        {
            "check": "pg_restore completed",
            "result": "PASS" if not error and checks[0]["result"] == "PASS" else "FAIL",
            "detail": error,
        }
    )
    expected_counts = cast(dict[str, int], entry["row_counts"])
    mismatched = sorted(
        t
        for t in set(expected_counts) | set(counts)
        if expected_counts.get(t) != counts.get(t)
    )
    checks.append(
        {
            "check": "row count of every table equals the dump snapshot",
            "tables": len(expected_counts),
            "rows": sum(expected_counts.values()),
            "mismatched_tables": mismatched,
            "result": "PASS" if counts and not mismatched else "FAIL",
        }
    )
    checks.append(
        {
            "check": "schema-version tables equal the dump snapshot",
            "tables": sorted(entry["schema_versions"]),
            "result": "PASS"
            if counts and versions == entry["schema_versions"]
            else "FAIL",
        }
    )
    ended = clock()
    result = "PASS" if all(c["result"] == "PASS" for c in checks) else "FAIL"
    record: dict[str, Any] = {
        "schema": DRILL_SCHEMA,
        "drill_id": f"DRILL-{started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}",
        "drill_type": "RESTORE-PG-001",
        "backup_source": {
            "backup_set_id": manifest["backup_set_id"],
            "location": str(path),
            "database": database,
            "created_at": manifest["created_at"],
            "release_manifest_id": manifest["release_manifest_id"],
        },
        "target_release": target_release,
        "environment_id": environment_id,
        "target": {"kind": "isolated PostgreSQL container", "image": PG_IMAGE},
        "started_at": stamp(started),
        "ended_at": stamp(ended),
        "duration_s": (ended - started).total_seconds(),
        "checks": checks,
        "validation_result": result,
        "scope_note": "database restore only; DB import success is not whole-system "
        "recovery (DR-INV-17); RESTORE-HOST-001 is a separate drill",
    }
    found = drill_problems(record)
    if found:
        raise BackupFailed("drill record incomplete: " + "; ".join(found))
    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(out_dir / f"{record['drill_id']}.json", record)
    return record


# --- Status and retention -----------------------------------------------------


def backup_sets(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    found: list[tuple[Path, dict[str, Any]]] = []
    if not root.is_dir():
        return found
    for path in sorted(root.iterdir()):
        if path.is_dir() and SET_ID.match(path.name):
            found.append((path, load_set(path)))
    return found


def status(root: Path, *, clock: Callable[[], dt.datetime] = now) -> dict[str, Any]:
    verified = [
        (path, manifest)
        for path, manifest in backup_sets(root)
        if (v := latest_verification(path)) is not None and v.get("result") == "PASS"
    ]
    record: dict[str, Any] = {
        "schema": "cap.backup-status/v1",
        "requirement": "NFR-REC-001",
        "observed_at": stamp(clock()),
        "rpo_threshold_h": RPO.total_seconds() / 3600,
        "newest_verified_set": None,
        "recovery_point_age_h": None,
        "result": "FAIL",
    }
    if verified:
        path, manifest = max(verified, key=lambda item: item[1]["created_at"])
        age = clock() - parse_stamp(manifest["created_at"])
        record["newest_verified_set"] = manifest["backup_set_id"]
        record["recovery_point_age_h"] = round(age.total_seconds() / 3600, 2)
        record["off_host_copies"] = len(
            [
                p
                for p in path.glob("offhost-*.json")
                if read_json(p).get("result") == "PASS"
            ]
        )
        record["result"] = "PASS" if age <= RPO else "FAIL"
    return record


def prune_plan(sets: Iterable[tuple[Path, dict[str, Any]]]) -> list[Path]:
    rolling = sorted(
        ((p, m) for p, m in sets if m.get("retention_class") == "ROLLING"),
        key=lambda item: item[1]["created_at"],
        reverse=True,
    )
    keep: set[Path] = {p for p, _ in rolling[:7]}
    newest_per_week: dict[tuple[int, int], Path] = {}
    for path, manifest in rolling:  # newest first, so the first per week wins
        year, week, _ = parse_stamp(manifest["created_at"]).isocalendar()
        newest_per_week.setdefault((year, week), path)
    keep |= {path for _, path in sorted(newest_per_week.items(), reverse=True)[:4]}
    return [p for p, _ in rolling if p not in keep]


# --- Scheduled run --------------------------------------------------------------


def stack_env(project: Path) -> dict[str, str]:
    """``KEY=VALUE`` lines of ``infra/compose/stack.sh env`` (values never printed)."""
    done = subprocess.run(
        ["bash", str(project / "infra/compose/stack.sh"), "env"],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode:
        raise Unreadable(f"stack.sh env failed (exit {done.returncode})")
    values: dict[str, str] = {}
    for line in done.stdout.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def scheduled(root: Path, project: Path, offhost_target: str | None) -> int:
    """Daily run (RPO <= 24 h): create + verify, off-host copy when a target is
    configured, rolling retention, then the RPO status. Worst exit code wins."""
    os.environ.update(stack_env(project))
    context = deployment_context(None, None, project)
    result = create_backup_set(root, DockerPostgres(), S3Objects(os.environ), context)
    worst = 1 if result.problems else 0
    record = verify_backup_set(result.path, DockerPostgres())
    print(f"{result.manifest['backup_set_id']}: verify {record['result']}")
    worst = max(worst, 0 if record["result"] == "PASS" else 1)
    if offhost_target and record["result"] == "PASS":
        copy = offhost_copy(result.path, offhost_target)
        print(
            f"off-host copy to {copy['target']}: {copy['result']} in {copy['duration_s']} s"
        )
        worst = max(worst, 0 if copy["result"] == "PASS" else 1)
    elif not offhost_target:
        # Same-host copies are not DR (DR-INV-01): stay visible until a target exists.
        print(
            "WARNING: CAP_BACKUP_OFFHOST is not set; no off-host copy was made",
            file=sys.stderr,
        )
    for path in prune_plan(backup_sets(root)):
        shutil.rmtree(path)
        print(f"pruned {path.name}")
    state = status(root)
    print(
        f"RPO: newest verified set {state['recovery_point_age_h']} h old: {state['result']}"
    )
    return max(worst, 0 if state["result"] == "PASS" else 1)


# --- CLI ----------------------------------------------------------------------


def _root(args: argparse.Namespace) -> Path:
    return Path(
        args.root or os.environ.get("CAP_BACKUP_ROOT") or DEFAULT_ROOT
    ).expanduser()


def _set_path(args: argparse.Namespace) -> Path:
    root = _root(args)
    if args.set == "latest":
        sets = backup_sets(root)
        if not sets:
            raise Unreadable(f"no BackupSet under {root}")
        return max(sets, key=lambda item: item[1]["created_at"])[0]
    if not SET_ID.match(args.set):
        raise Unreadable(f"{args.set!r} is not a BackupSetID")
    return root / args.set


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cap_backup", description="WP-DR-001 backups")
    parser.add_argument("--root", help="BackupSet root (CAP_BACKUP_ROOT)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    create = sub.add_parser("create")
    create.add_argument("--kind", choices=["DAILY", "MILESTONE"], default="DAILY")
    create.add_argument("--environment-id")
    create.add_argument("--release-id")
    create.add_argument("--source", type=Path, help="checkout the stack runs from")
    create.add_argument(
        "--no-objects", action="store_true", help="RC-A only (no RC-B bucket)"
    )
    create.add_argument(
        "--verify", action="store_true", help="verify right after creation"
    )
    for name in ("verify", "offhost"):
        cmd = sub.add_parser(name)
        cmd.add_argument("set", help="BackupSetID or 'latest'")
        if name == "offhost":
            cmd.add_argument("--target", default=os.environ.get("CAP_BACKUP_OFFHOST"))
    drill = sub.add_parser("drill-pg")
    drill.add_argument("set")
    drill.add_argument("--database", default="cap")
    drill.add_argument("--target-release")
    drill.add_argument("--environment-id", default="integration")
    drill.add_argument("--out", type=Path)
    sub.add_parser("status")
    sched = sub.add_parser("scheduled", help="daily systemd run")
    sched.add_argument(
        "--project", type=Path, default=Path(os.environ.get("CAP_PROJECT_ROOT", "."))
    )
    prune = sub.add_parser("prune")
    prune.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "create":
            context = deployment_context(
                args.environment_id, args.release_id, args.source
            )
            objects = None if args.no_objects else S3Objects(os.environ)
            result = create_backup_set(
                _root(args), DockerPostgres(), objects, context, kind=args.kind
            )
            manifest = result.manifest
            print(
                f"{manifest['backup_set_id']}: {len(manifest['db_backups'])} databases, "
                f"{len(manifest['object_backup']['objects'])} RC-B objects, "
                f"release {manifest['release_manifest_id']} ({manifest['release_manifest_source']})"
            )
            for problem in result.problems:
                print(f"PROBLEM: {problem}", file=sys.stderr)
            if args.verify:
                record = verify_backup_set(result.path, DockerPostgres())
                print(f"verify: {record['result']} ({record['files_verified']} files)")
                return 0 if record["result"] == "PASS" else 1
            return 1 if result.problems else 0
        if args.cmd == "verify":
            record = verify_backup_set(_set_path(args), DockerPostgres())
            print(json.dumps(record, indent=2))
            return 0 if record["result"] == "PASS" else 1
        if args.cmd == "offhost":
            if not args.target:
                raise Unreadable(
                    "no off-host target: set CAP_BACKUP_OFFHOST or pass --target"
                )
            record = offhost_copy(_set_path(args), args.target)
            print(json.dumps(record, indent=2))
            return 0 if record["result"] == "PASS" else 1
        if args.cmd == "drill-pg":
            path = _set_path(args)
            record = drill_pg(
                path,
                args.database,
                DockerScratch(),
                target_release=args.target_release
                or load_set(path)["release_manifest_id"],
                environment_id=args.environment_id,
                out_dir=args.out or _root(args).parent / "drills",
            )
            print(json.dumps(record, indent=2))
            return 0 if record["validation_result"] == "PASS" else 1
        if args.cmd == "status":
            record = status(_root(args))
            print(json.dumps(record, indent=2))
            return 0 if record["result"] == "PASS" else 1
        if args.cmd == "scheduled":
            return scheduled(
                _root(args),
                args.project.resolve(),
                os.environ.get("CAP_BACKUP_OFFHOST"),
            )
        if args.cmd == "prune":
            doomed = prune_plan(backup_sets(_root(args)))
            for path in doomed:
                print(("pruning " if args.apply else "would prune ") + path.name)
                if args.apply:
                    shutil.rmtree(path)
            return 0
    except Unreadable as exc:
        print(f"cap_backup UNREADABLE: {exc}", file=sys.stderr)
        return 2
    except BackupFailed as exc:
        print(f"cap_backup FAILED: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
