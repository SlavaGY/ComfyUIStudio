import json

import pytest
from fastapi.testclient import TestClient

from comfyui_studio.ieditor.backend import config_store, main

IMAGES = [f"ieditor/ieditor_{digit * 32}.png" for digit in ("1", "2")]


@pytest.fixture
def draft_clients(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "DATA_DIR", tmp_path)
    return TestClient(main.app), TestClient(main.app)


def test_draft_revision_protects_two_editing_sessions(tmp_path, draft_clients):
    desktop, phone = draft_clients
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"prompt": "Legacy draft", "images": IMAGES}), encoding="utf-8")

    original = desktop.get("/api/state").json()
    assert original == {"prompt": "Legacy draft", "images": IMAGES, "revision": 0}
    assert phone.get("/api/state").json() == original

    desktop_edit = {**original, "prompt": "Desktop edit"}
    saved = desktop.put("/api/state", json=desktop_edit)
    assert saved.json() == {"ok": True, "revision": 1}
    assert desktop.put("/api/state", json=desktop_edit).json() == saved.json()

    phone_edit = {**original, "prompt": "Phone edit"}
    conflict = phone.put("/api/state", json=phone_edit)
    assert conflict.status_code == 409
    server = conflict.json()["detail"]["draft"]
    assert server["prompt"] == "Desktop edit"
    assert server["revision"] == 1
    assert server["images"] == IMAGES
    assert desktop.get("/api/state").json() == server

    result = phone.put("/api/state", json={**phone_edit, "revision": server["revision"]})
    assert result.json() == {"ok": True, "revision": 2}
    assert desktop.get("/api/state").json()["prompt"] == "Phone edit"
    assert desktop.get("/api/state").json()["images"] == IMAGES


@pytest.mark.parametrize("status", ["corrupt", "unreadable"])
def test_unavailable_draft_is_preserved(status, tmp_path, draft_clients, monkeypatch):
    client, _other = draft_clients
    path = tmp_path / "state.json"
    draft = '{"prompt": "Saved", "images": '
    path.write_text(draft, encoding="utf-8")
    if status == "unreadable":
        from comfyui_studio.jsonfile import UNREADABLE, JsonLoad

        monkeypatch.setattr(config_store, "load_json", lambda _path: JsonLoad(None, UNREADABLE))

    assert client.get("/api/state").status_code == 503
    assert client.put("/api/state", json={"prompt": "Replacement", "revision": 0}).status_code == 503
    assert path.read_text(encoding="utf-8") == draft
