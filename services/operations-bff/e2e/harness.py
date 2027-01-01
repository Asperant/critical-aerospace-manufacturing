"""Browser-test harness: a real operations-bff process over HTTPS.

Serves the built Command Center from the same origin as the BFF, exactly as the
canonical single-entry-point topology does. The external boundaries are
deterministic application ports, not real services: a scripted identity provider
(no Keycloak), fixture-backed Core and Twin readers and an always-empty
Automation history reader (no real backends). The
`/__control` routes exist only here, to put those fakes into a state for a test.
Nothing in this file is part of the shipped service.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import secrets
import struct
import tempfile
import zlib
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from operations_bff.actor import ActorContext
from operations_bff.api import create_app
from operations_bff.bounded_auth import BoundedTestAuth
from operations_bff.config import CookieSettings, LoginConfig, SessionConfig
from operations_bff.facility_state import (
    EquipmentState,
    FacilityStateQuery,
    FacilityStateService,
    FacilityStateSnapshot,
    LotState,
    RoutePosition,
)
from operations_bff.idp import AuthorizationRequest, IdentityProviderError
from operations_bff.incident_timeline import (
    AUTOMATION_HISTORY_CONTRACT,
    AUTOMATION_HISTORY_PROJECTION,
    IncidentTimelineQuery,
    IncidentTimelineService,
)
from operations_bff.inspection import InspectionGrant
from operations_bff.login import InMemoryLoginStore, LoginService, pkce_challenge
from operations_bff.observability import configure_access_log
from operations_bff.overview import (
    AttentionFact,
    OverviewQuery,
    OverviewService,
    SourceSnapshot,
    SourceUnavailable,
)
from operations_bff.session import (
    AuthenticatedIdentity,
    InMemorySessionStore,
    SessionManager,
)

CONTRACTS = Path(__file__).resolve().parents[1] / "contracts" / "v1"
IDENTITY = AuthenticatedIdentity(
    subject="U-E2E-01",
    display_name="E2E Operator",
    roles=("ops-controller",),
    environment_id="ENV-E2E",
)
# Held by the scripted provider and never returned by any BFF response.
PROVIDER_SECRETS = ("E2E-ACCESS-TOKEN", "E2E-REFRESH-TOKEN", "E2E-ID-TOKEN")


class ScriptedIdentityProvider:
    """Deterministic stand-in for the provider port; checks PKCE and nonce."""

    def __init__(self, origin: str, test_auth: BoundedTestAuth) -> None:
        self._origin = origin
        self._test_auth = test_auth
        self._requests: dict[str, AuthorizationRequest] = {}
        self._codes: dict[str, AuthorizationRequest] = {}

    def authorization_url(self, request: AuthorizationRequest) -> str:
        self._requests[request.state] = request
        return f"{self._origin}/__fake-idp/authorize?state={request.state}"

    def issue_code(self, state: str) -> str:
        request = self._requests.pop(state, None)
        if request is None:
            raise HTTPException(status_code=400)
        code = secrets.token_urlsafe(16)
        self._codes[code] = request
        return code

    def complete(
        self,
        *,
        code: str,
        code_verifier: str,
        nonce: str,
        redirect_uri: str | None = None,
    ) -> AuthenticatedIdentity:
        del redirect_uri
        request = self._codes.pop(code, None)
        if (
            request is None
            or pkce_challenge(code_verifier) != request.code_challenge
            or nonce != request.nonce
        ):
            raise IdentityProviderError
        self._test_auth.record_use()
        return IDENTITY


class FixtureReader:
    """Fixture-backed attention reader with a switchable failure mode."""

    def __init__(self, snapshot: SourceSnapshot) -> None:
        self._base = snapshot
        self.name = snapshot.source
        self.down = False
        self.freshness: str | None = None

    def read(self, query: OverviewQuery) -> SourceSnapshot:
        del query
        if self.down:
            raise SourceUnavailable
        if self.freshness is not None:
            return replace(self._base, freshness=self.freshness)
        return self._base


class FacilityFixtureReader:
    """Fixture-backed Twin state for the facility-state browser surface."""

    name = "digital-twin-service"

    def __init__(self) -> None:
        payload: dict[str, Any] = json.loads(
            (CONTRACTS / "facility-state.normal.json").read_text("utf-8")
        )
        meta = payload["meta"]
        facility = payload["facility"]
        self._base = FacilityStateSnapshot(
            source=self.name,
            revision=meta["sources"][0]["revision"],
            as_of=datetime.fromisoformat(meta["as_of"]),
            freshness=meta["freshness"],
            equipment=tuple(
                EquipmentState(
                    equipment_id=item["equipment_id"],
                    revision=item["revision"],
                    equipment_state=item["equipment_state"],
                    maintenance_state=item["maintenance_state"],
                    epistemic_class=item["epistemic_class"],
                    freshness=item["freshness"],
                )
                for item in facility["equipment"]
            ),
            lots=tuple(
                LotState(
                    lot_id=item["lot_id"],
                    revision=item["revision"],
                    lifecycle_state=item["lifecycle_state"],
                    execution_state=item["execution_state"],
                    hold_state=item["hold_state"],
                    route_position=RoutePosition(
                        route_id=item["route_position"]["route_id"],
                        visit_id=item["route_position"]["visit_id"],
                        position=item["route_position"]["position"],
                        operation_class_id=item["route_position"]["operation_class_id"],
                    ),
                    epistemic_class=item["epistemic_class"],
                    freshness=item["freshness"],
                )
                for item in facility["lots"]
            ),
        )
        self._initial = self._base
        self.down = False
        self.freshness: str | None = None
        self._advance_count = 0

    def reset(self) -> None:
        self._base = self._initial
        self.down = False
        self.freshness = None
        self._advance_count = 0

    def mark_current(self) -> str:
        """Advance the test-only Twin lot state and return its source as-of time."""
        self._advance_count += 1
        target = self._base.lots[0] if self._base.lots else None
        lots = tuple(
            replace(
                lot,
                revision=f"{lot.revision}-current-{self._advance_count}",
                execution_state="WAITING",
                hold_state="MATERIAL_HOLD-BENCH",
            )
            if target is not None and lot.lot_id == target.lot_id
            else lot
            for lot in self._base.lots
        )
        self._base = replace(
            self._base,
            revision=f"fixture-twin-{self._advance_count}",
            as_of=datetime.now(UTC),
            lots=lots,
        )
        return self._base.as_of.isoformat()

    @property
    def bench_lot(self) -> LotState | None:
        return self._base.lots[0] if self._base.lots else None

    def read(self, query: FacilityStateQuery) -> FacilityStateSnapshot:
        del query
        if self.down:
            raise SourceUnavailable
        if self.freshness is not None:
            return replace(self._base, freshness=self.freshness)
        return self._base


class EmptyAutomationHistoryReader:
    """Test-only: Automation history that never has any recorded workflow."""

    def read(self, query: IncidentTimelineQuery) -> Mapping[str, Any]:
        return {
            "contract_version": AUTOMATION_HISTORY_CONTRACT,
            "projection_authority": AUTOMATION_HISTORY_PROJECTION,
            "world_id": query.world_id,
            "items": [],
        }


def fixture_readers() -> dict[str, FixtureReader]:
    fixture: dict[str, Any] = json.loads(
        (CONTRACTS / "overview-query.normal.json").read_text("utf-8")
    )
    readers: dict[str, FixtureReader] = {}
    for source in fixture["meta"]["sources"]:
        items = tuple(
            AttentionFact(
                item_id=i["item_id"],
                kind=i["kind"],
                epistemic_class=i["epistemic_class"],
                subject_type=i["subject"]["entity_type"],
                subject_id=i["subject"]["entity_id"],
                summary=i["summary"],
            )
            for i in fixture["needs_attention"]
            if i["source"] == source["source"]
        )
        readers[source["source"]] = FixtureReader(
            SourceSnapshot(
                source=source["source"],
                revision=source["revision"],
                as_of=datetime.fromisoformat(source["as_of"]),
                freshness=source["freshness"],
                items=items,
            )
        )
    return readers


def self_signed_certificate(directory: Path) -> tuple[Path, Path]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    key_path, cert_path = directory / "key.pem", directory / "cert.pem"
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return key_path, cert_path


def inspection_png(*, mask: bool) -> bytes:
    """Two synthetic indications matching the Vision golden fixture at 600x400."""

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload))
        )

    raw = bytearray()
    for y in range(400):
        raw.append(0)
        for x in range(600):
            scratch = 72 <= y < 156 and abs(x - 255 - (y - 72) * 0.4) < 3
            spot = ((x - 435) / 14) ** 2 + ((y - 228) / 7) ** 2 < 1
            gray = 98 + (x * 17 + y * 3) % 11 + (x // 75) % 2 * 12
            raw.append(
                (255 if scratch else 0)
                if mask
                else (220 if scratch else 32 if spot else gray)
            )
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 600, 400, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class InspectionFixture:
    """Only the test identity can view this isolated synthetic observation."""

    def __init__(self) -> None:
        path = (
            CONTRACTS.parents[2]
            / "vision-service/contracts/v1/inspection-observation.defect-candidates.json"
        )
        obs = json.loads(path.read_text())
        actor = ActorContext(
            IDENTITY.subject,
            IDENTITY.roles,
            IDENTITY.environment_id,
            obs["context"]["world_id"],
        )
        self.grant = InspectionGrant(actor, obs, True, False)
        self.images: dict[str, bytes] = {}
        for ref in (obs["source_artifact"], obs["defects"][0]["mask_artifact"]):
            data = inspection_png(mask=ref["artifact_type"] == "inspection_mask")
            ref["checksum"]["value"] = sha256(data).hexdigest()
            self.images[ref["artifact_id"]] = data

    def lookup(
        self, actor: ActorContext, observation_id: str
    ) -> InspectionGrant | None:
        if (
            actor != self.grant.actor
            or observation_id != self.grant.observation["observation_id"]
        ):
            return None
        return self.grant

    def read_available(
        self, grant: InspectionGrant, reference: dict[str, Any]
    ) -> bytes:
        if grant is not self.grant:
            raise ValueError("unexpected grant")
        return self.images[reference["artifact_id"]]


def build(origin: str, dist: Path) -> Any:
    sessions_store = InMemorySessionStore()
    logins_store = InMemoryLoginStore()
    manager = SessionManager(
        sessions_store,
        SessionConfig(
            absolute_ttl=timedelta(hours=1),
            idle_ttl=timedelta(minutes=30),
            rotate_after=timedelta(minutes=15),
        ),
    )
    # Bounded test-auth (WP-SEC-006): refused outside LOCAL/CI_EPHEMERAL.
    test_auth = BoundedTestAuth(
        os.environ.get("CAP_ENVIRONMENT_CLASS", "LOCAL"), "browser component tests"
    )
    provider = ScriptedIdentityProvider(origin, test_auth)
    readers = fixture_readers()
    core, twin = readers["manufacturing-core"], readers["digital-twin-service"]
    facility_reader = FacilityFixtureReader()
    app = create_app(
        manager,
        cookie=CookieSettings(same_site="lax"),
        login=LoginService(provider, logins_store, manager, LoginConfig()),
        inspections=InspectionFixture(),
        overview=OverviewService(core, [twin]),
        facility_state=FacilityStateService(facility_reader),
        incident_timeline=IncidentTimelineService(EmptyAutomationHistoryReader()),
        test_auth=test_auth,
    )

    @app.get("/__fake-idp/authorize", include_in_schema=False)
    def authorize(state: str) -> RedirectResponse:  # pyright: ignore[reportUnusedFunction]
        code = provider.issue_code(state)
        return RedirectResponse(
            f"/v1/session/callback?code={code}&state={state}", status_code=302
        )

    @app.post("/__control/reset", include_in_schema=False)
    def reset() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        sessions_store._records.clear()  # pyright: ignore[reportPrivateUsage]
        logins_store._items.clear()  # pyright: ignore[reportPrivateUsage]
        for reader in readers.values():
            reader.down = False
            reader.freshness = None
        facility_reader.down = False
        facility_reader.freshness = None
        return {"status": "reset"}

    @app.post("/__control/mode/{mode}", include_in_schema=False)
    def mode(mode: str) -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        if mode == "ok":
            for reader in readers.values():
                reader.down = False
                reader.freshness = None
            facility_reader.down = False
            facility_reader.freshness = None
        elif mode == "twin_down":
            twin.down = True
            facility_reader.down = True
        elif mode == "core_down":
            core.down = True
        elif mode == "twin_stale":
            twin.freshness = "STALE"
            facility_reader.freshness = "STALE"
        else:
            raise HTTPException(status_code=404)
        return {"status": mode}

    @app.post("/__control/twin/mark-current", include_in_schema=False)
    def twin_mark_current() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        as_of = facility_reader.mark_current()
        lot = facility_reader.bench_lot
        if lot is None:
            raise HTTPException(status_code=503, detail="Twin fixture has no lot")
        return {
            "as_of": as_of,
            "lot_id": lot.lot_id,
            "execution_state": lot.execution_state,
            "hold_state": lot.hold_state,
        }

    @app.post("/__control/twin/reset", include_in_schema=False)
    def twin_reset() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        facility_reader.reset()
        return {"status": "reset"}

    @app.post("/__control/expire-sessions", include_in_schema=False)
    def expire() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        sessions_store._records.clear()  # pyright: ignore[reportPrivateUsage]
        return {"status": "expired"}

    @app.get("/__control/provider-secrets", include_in_schema=False)
    def provider_secrets() -> list[str]:  # pyright: ignore[reportUnusedFunction]
        return list(PROVIDER_SECRETS)

    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:  # pyright: ignore[reportUnusedFunction]
        if path.startswith(("v1/", "__")):
            raise HTTPException(status_code=404)
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--dist", type=Path, required=True)
    args = parser.parse_args()
    origin = f"https://127.0.0.1:{args.port}"
    configure_access_log()
    with tempfile.TemporaryDirectory() as directory:
        key_path, cert_path = self_signed_certificate(Path(directory))
        uvicorn.run(
            build(origin, args.dist),
            host="127.0.0.1",
            port=args.port,
            ssl_keyfile=str(key_path),
            ssl_certfile=str(cert_path),
            log_level="warning",
        )


if __name__ == "__main__":
    main()
