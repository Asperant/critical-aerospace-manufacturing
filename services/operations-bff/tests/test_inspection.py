import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from operations_bff.actor import ActorContext
from operations_bff.api import create_app
from operations_bff.config import COOKIE_NAME, CookieSettings
from operations_bff.inspection import InspectionGrant
from operations_bff.session import InMemorySessionStore, SessionManager
from test_overview import NOW, OPERATOR


class Reader:
    def __init__(self) -> None:
        path = (
            Path(__file__).resolve().parents[2]
            / "vision-service/contracts/v1/inspection-observation.defect-candidates.json"
        )
        obs = json.loads(path.read_text())
        actor = ActorContext(
            OPERATOR.subject,
            OPERATOR.roles,
            OPERATOR.environment_id,
            obs["context"]["world_id"],
        )
        self.grant = InspectionGrant(actor, obs, True, False)
        self.blobs = {}
        for ref in [obs["source_artifact"], obs["defects"][0]["mask_artifact"]]:
            data = b"\x89PNG\r\n\x1a\n" + ref["artifact_type"].encode()
            self.blobs[ref["artifact_id"]] = data
            ref["checksum"]["value"] = sha256(data).hexdigest()

    def lookup(self, actor: ActorContext, observation_id: str) -> InspectionGrant:
        return self.grant

    def read_available(
        self, grant: InspectionGrant, reference: dict[str, Any]
    ) -> bytes:
        return self.blobs[reference["artifact_id"]]


def test_session_binding_and_scoped_images() -> None:
    reader = Reader()
    manager = SessionManager(InMemorySessionStore())
    app = create_app(
        manager,
        cookie=CookieSettings(same_site="lax"),
        clock=lambda: NOW,
        inspections=reader,
    )
    client = TestClient(app, base_url="https://testserver")
    obs = reader.grant.observation
    q = {
        "world_id": obs["context"]["world_id"],
        "observation_id": obs["observation_id"],
    }
    url = "/v1/inspections"
    assert client.get(url, params=q).status_code == 401
    client.cookies.set(COOKIE_NAME, manager.create(OPERATOR, NOW).session_id)
    assert client.get(url, params=q).json() == obs
    for key in q:
        assert client.get(url, params={**q, key: "other"}).status_code == 403
    image = url + "/image"
    result = client.get(image, params=q)
    assert result.content.endswith(b"inspection_image")
    assert "no-store" in result.headers["cache-control"]
    assert client.get(image, params={**q, "defect_id": "D-1"}).content.endswith(
        b"inspection_mask"
    )
    assert client.get(image, params={**q, "defect_id": "D-2"}).status_code == 403
    reader.blobs[obs["source_artifact"]["artifact_id"]] = b"broken"
    assert client.get(image, params=q).status_code == 503
    original = reader.grant
    for grant in [
        replace(original, shadow=True),
        replace(original, accepted=False),
        replace(original, actor=replace(original.actor, actor_id="other")),
    ]:
        reader.grant = grant
        assert client.get(image, params=q).status_code == 403
