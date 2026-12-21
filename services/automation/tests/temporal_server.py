"""The SDK's time-skipping test server, verified before it is ever executed.

Source: the artifact ``temporal.download`` names for sdk-python 1.38.0 (read
2026-12-18): test server 1.42.0. The pinned archive is downloaded, its hash and the
hash of its one binary are checked, and only then is the file made executable and
started. A download or hash failure fails the tests. A binary named by
``CAP_TEMPORAL_TEST_SERVER`` is checked the same way.

It is a test double for the engine: not the shared server (1.32.1), not DEP-095 and
not acceptance evidence.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import platform
import tarfile
import urllib.request
from collections.abc import Callable, Coroutine, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import pytest
from temporalio.testing import WorkflowEnvironment

T = TypeVar("T")
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_BINARY_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True)
class Pin:
    version: str
    url: str
    member: str
    archive_sha256: str
    binary_sha256: str


_NAME = "temporal-test-server_1.42.0_linux_amd64"
PINS = {
    ("Linux", "x86_64"): Pin(
        "1.42.0",
        "https://temporal.download/assets/temporalio/sdk-java/releases/download/"
        f"v1.42.0/{_NAME}.tar.gz",
        f"{_NAME}/temporal-test-server",
        "ccef8814fe9207483ffd21db3588455f85f5cbf47b53c43e66e87d7afd0fd334",
        "01f6c209c07b22a06ff6df4a47d6c4e61f5846463ffb36884e18f39f29a7c832",
    )
}


def pinned() -> Pin:
    pin = PINS.get((platform.system(), platform.machine()))
    assert pin, "no pinned test server for this platform"
    return pin


def download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "cap-tests"})
    with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
        data = response.read(MAX_ARCHIVE_BYTES + 1)
    return data


def _check(data: bytes, expected: str, what: str) -> None:
    found = hashlib.sha256(data).hexdigest()
    assert found == expected, f"{what} hash mismatch: {found}"


def verified_file(path: Path, pin: Pin) -> str:
    _check(path.read_bytes(), pin.binary_sha256, "test server")
    return str(path)


def fetch(pin: Pin, directory: Path, get: Callable[[str], bytes] = download) -> str:
    """Write the pinned binary into ``directory``; executable only once verified.

    One named member is read into memory; nothing is extracted by path.
    """
    assert pin.url.startswith("https://"), "the pin must use https"
    archive = get(pin.url)
    assert len(archive) <= MAX_ARCHIVE_BYTES, "archive is larger than allowed"
    _check(archive, pin.archive_sha256, "archive")
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        member = tar.getmember(pin.member)
        assert member.isfile() and member.size <= MAX_BINARY_BYTES, "bad member"
        source = tar.extractfile(member)
        assert source is not None
        binary = source.read(MAX_BINARY_BYTES + 1)
    _check(binary, pin.binary_sha256, "test server")
    target = directory / "temporal-test-server"
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as out:
        out.write(binary)
    target.chmod(0o700)
    return str(target)


class Engine:
    def __init__(self, loop: asyncio.AbstractEventLoop, env: WorkflowEnvironment):
        self.loop = loop
        self.env = env

    def run(self, work: Coroutine[Any, Any, T]) -> T:
        return self.loop.run_until_complete(asyncio.wait_for(work, 90))


@pytest.fixture(scope="session")
def engine(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Engine]:
    cached = os.environ.get("CAP_TEMPORAL_TEST_SERVER")
    path = (
        verified_file(Path(cached), pinned())
        if cached
        else fetch(pinned(), tmp_path_factory.mktemp("temporal-test-server"))
    )
    loop = asyncio.new_event_loop()
    env = loop.run_until_complete(
        WorkflowEnvironment.start_time_skipping(test_server_existing_path=path)
    )
    try:
        yield Engine(loop, env)
    finally:
        loop.run_until_complete(env.shutdown())
        loop.close()
