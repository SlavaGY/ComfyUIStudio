from fastapi.testclient import TestClient

from comfyui_studio.remote import auth, pc_status
from comfyui_studio.remote.app import app
from comfyui_studio.remote.device_store import create_device, revoke_device
from comfyui_studio.studio_appearance import TELEMETRY_KEY_ENV

PUBLISH = "/api/v1/remote/internal/pc-status"
READ = "/api/v1/remote/pc-status"


def test_pc_status_is_private_and_expires(monkeypatch):
    monkeypatch.setattr(pc_status, "_latest", None)
    monkeypatch.setenv(TELEMETRY_KEY_ENV, "test-launcher-key")
    client = TestClient(app, client=("127.0.0.1", 50000))
    phone = TestClient(app, client=("192.0.2.20", 50000))
    device, token = create_device("Telemetria")
    paired = {"Authorization": f"Bearer {token}"}
    snapshot = {
        "cpu_percent": 32.0,
        "gpu_available": True,
        "gpu_name": "GPU",
        "gpu_temp": 64,
        "queue_running": 1,
        "queue_pending": 0,
        "queue_eta_seconds": 42,
        "queue_step": 12,
        "queue_total_steps": 30,
    }

    assert phone.get(READ).status_code == 401
    touched = []
    monkeypatch.setattr(auth, "touch_last_seen", touched.append)
    assert phone.get(READ, headers=paired).json() is None
    assert client.post(PUBLISH, json=snapshot).status_code == 403
    key = {"X-Studio-Telemetry": "test-launcher-key"}
    assert phone.post(PUBLISH, headers=key, json=snapshot).status_code == 403
    assert client.post(PUBLISH, headers=key, json=snapshot).status_code == 204
    response = phone.get(READ, headers=paired)
    assert response.headers["cache-control"] == "no-store"
    assert {field: response.json()[field] for field in snapshot} == snapshot
    received_at, payload = pc_status._latest
    monkeypatch.setattr(
        pc_status, "_latest", (received_at - pc_status.SNAPSHOT_LIFETIME - 1, payload)
    )
    assert phone.get(READ, headers=paired).json() is None
    assert touched == []
    revoke_device(device)
    assert phone.get(READ, headers=paired).status_code == 401


def test_home_serves_both_new_modes_and_their_assets():
    client = TestClient(app)
    _device, token = create_device("Home")
    response = client.get("/remote/home", params={"token": token})
    assert response.status_code == 200
    assert 'value="legacy"' in response.text
    assert 'value="glass-city"' in response.text
    assert 'value="black-terminal"' in response.text
    assert 'id="pc-gpu-temp"' in response.text
    assert 'id="pc-diagnostics"' in response.text
    assert 'id="pc-chip"' in response.text
    for asset in ("home.css", "home.js", "city.png", "themes.css", "studio_themes.css", "background_poll.js"):
        assert client.get("/remote/ui/" + asset).status_code == 200
    assert client.get("/remote/ui/other.png").status_code == 404


def test_remote_home_reads_the_launcher_appearance(monkeypatch, tmp_path):
    from comfyui_studio import shared_theme
    from comfyui_studio.jsonfile import atomic_write_json

    config = tmp_path / "config.json"
    monkeypatch.setattr(shared_theme, "LAUNCHER_CONFIG_PATH", str(config))
    atomic_write_json(config, {"studio_interface": "glass-city"})
    client = TestClient(app)
    _device, token = create_device("Appearance")
    path = "/api/v1/remote/appearance"
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get(path).status_code == 401
    home = client.get("/", params={"token": token})
    assert 'data-interface="glass-city"' in home.text
    assert 'id="home-interface" disabled' in home.text
    assert client.get(path, headers=headers).json() == {
        "interface": "glass-city", "theme": "Glass City", "motion": True,
    }

    atomic_write_json(config, {"studio_interface": "black-terminal", "studio_motion": False})
    response = client.get(path, headers=headers)
    assert response.json() == {"interface": "black-terminal", "theme": "Black Terminal", "motion": False}
    assert response.headers["cache-control"] == "no-store"
