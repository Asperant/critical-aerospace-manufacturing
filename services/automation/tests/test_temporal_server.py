"""The test server download is verified before anything becomes executable."""

from __future__ import annotations

import dataclasses
import hashlib
import io
import stat
import tarfile
from pathlib import Path

import pytest
from temporal_server import MAX_ARCHIVE_BYTES, Pin, fetch, pinned, verified_file

BINARY = b"#!/bin/sh\nexit 0\n"


def archive(member: str = "dir/server", data: bytes = BINARY) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pin_for(data: bytes, **changes: str) -> Pin:
    pin = Pin("0", "https://example.invalid/a", "dir/server", sha(data), sha(BINARY))
    return dataclasses.replace(pin, **changes)


def test_a_verified_binary_is_written_and_made_executable(tmp_path: Path) -> None:
    data = archive()
    path = Path(fetch(pin_for(data), tmp_path, lambda _url: data))
    assert path.read_bytes() == BINARY
    assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert verified_file(path, pin_for(data)) == str(path)


@pytest.mark.parametrize(
    ("data", "changes", "error"),
    [
        (archive(), {"archive_sha256": "0" * 64}, "archive hash mismatch"),
        (archive(data=b"other"), {}, "test server hash mismatch"),
        (archive("../server"), {}, "dir/server"),
        (b"x" * (MAX_ARCHIVE_BYTES + 1), {}, "larger than allowed"),
        (archive(), {"url": "http://example.invalid/a"}, "https"),
    ],
    ids=["archive", "binary", "member", "size", "scheme"],
)
def test_anything_unverified_leaves_no_file(
    tmp_path: Path, data: bytes, changes: dict[str, str], error: str
) -> None:
    pin = pin_for(data, **changes)
    with pytest.raises((AssertionError, KeyError), match=error):
        fetch(pin, tmp_path, lambda _url: data)
    assert list(tmp_path.iterdir()) == []


def test_a_cached_binary_must_match_the_pin(tmp_path: Path) -> None:
    other = tmp_path / "server"
    other.write_bytes(b"not the server")
    with pytest.raises(AssertionError, match="hash mismatch"):
        verified_file(other, pinned())


def test_the_pin_is_one_exact_https_artifact() -> None:
    pin = pinned()
    assert pin.version == "1.42.0" and pin.url.startswith("https://temporal.download/")
    assert pin.member.endswith("/temporal-test-server")
    assert len(pin.archive_sha256) == len(pin.binary_sha256) == 64
