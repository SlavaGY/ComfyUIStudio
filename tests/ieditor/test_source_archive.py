"""Durable source archive, rehydration and backward-compatible history links."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import httpx
import pytest
from fastapi.testclient import TestClient

from comfyui_studio.ieditor.backend import config_store, main, source_store
from comfyui_studio.jsonfile import atomic_write_json
from comfyui_studio.launcher.core import constants

PNG = b"\x89PNG\r\n\x1a\n" + b"source image"
REF = "ieditor/ieditor_" + hashlib.sha256(PNG).hexdigest() + ".png"
OLD_REF = "ieditor/ieditor_" + "a" * 32 + ".png"
JOB = "00000000-0000-4000-8000-000000000001"


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "DATA_DIR", tmp_path / "data")
    config_file = tmp_path / "launcher.json"
    monkeypatch.setattr(constants, "CONFIG_PATH", str(config_file))
    directory = tmp_path / "chosen sources"
    atomic_write_json(config_file, {"ieditor": {"sources_dir": str(directory)}})
    return directory, config_file


@pytest.fixture
def api(archive, monkeypatch):
    class Comfy:
        base_url = "http://comfy.invalid:8188"
        timeout = 10

        def view_image_url(self, *args):
            return self.base_url + "/view"

    monkeypatch.setattr(main, "get_client", lambda *args: Comfy())
    requests = []

    def upstream(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, content=PNG)
        body = request.read()
        name = body.split(b'filename="', 1)[1].split(b'"', 1)[0].decode()
        return httpx.Response(200, json={"name": name, "subfolder": "ieditor"})

    original = httpx.Client
    monkeypatch.setattr(main.httpx, "Client", lambda **kwargs: original(transport=httpx.MockTransport(upstream)))
    with TestClient(main.app) as client:
        yield client, requests


def test_upload_saves_exact_original_once_even_when_renamed(api, archive):
    client, _ = api
    for filename in ("original.png", "another name.png"):
        response = client.post("/api/upload-image", files={"file": (filename, PNG)})
        assert response.status_code == 200
        assert response.json()["image"] == REF
    directory, _ = archive
    assert [file.read_bytes() for file in directory.iterdir()] == [PNG]
    # A different image of the same size/extension must not be discarded.
    client.post("/api/upload-image", files={"file": ("original.png", PNG[:-1] + b"X")})
    assert len(list(directory.iterdir())) == 2


def test_archived_image_opens_without_contacting_comfy(api):
    client, requests = api
    source_store.remember(REF, BytesIO(PNG))
    response = client.get("/api/image", params={"filename": REF.split("/")[1], "subfolder": "ieditor", "type": "input"})
    assert response.status_code == 200 and response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert requests == []


def test_restore_reuploads_archive_and_keeps_prompt_and_both_slots(api):
    client, requests = api
    source_store.remember(REF, BytesIO(PNG))
    config_store.remember_job({"prompt_id": JOB, "input_images": [REF, REF], "prompt": "Original prompt"})
    response = client.post(f"/api/jobs/{JOB}/restore")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["prompt"] == "Original prompt"
    assert [source["image"] for source in data["images"]] == [REF, REF]
    assert [request.method for request in requests] == ["POST", "POST"]
    assert len(list(source_store.find(REF).parent.iterdir())) == 1


def test_legacy_restore_archives_input_and_preserves_old_history_url(api):
    client, requests = api
    config_store.remember_job({"prompt_id": JOB, "input_images": [OLD_REF], "prompt": "Old prompt"})
    restored = client.post(f"/api/jobs/{JOB}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["images"][0]["image"] == REF
    assert [request.method for request in requests] == ["GET", "POST"]
    assert source_store.find(OLD_REF) == source_store.find(REF)
    assert len(list(source_store.find(REF).parent.iterdir())) == 1


def test_changing_folder_keeps_old_links_and_avoids_duplicate_in_new_folder(archive):
    directory, config_file = archive
    first = source_store.remember(REF, BytesIO(PNG))
    second_directory = directory.parent / "second"
    atomic_write_json(config_file, {"ieditor": {"sources_dir": str(second_directory)}})
    assert source_store.remember(REF, BytesIO(PNG)) == first
    assert source_store.find(REF) == first
    assert not second_directory.exists()
    other = REF.replace(hashlib.sha256(PNG).hexdigest(), hashlib.sha256(PNG + b"other").hexdigest())
    assert source_store.remember(other, BytesIO(PNG + b"other")).parent == second_directory


def test_simultaneous_identical_uploads_publish_one_complete_file(archive):
    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(lambda _: source_store.remember(REF, BytesIO(PNG)), range(8)))
    assert len(set(paths)) == 1
    assert paths[0].read_bytes() == PNG
    assert len(list(archive[0].iterdir())) == 1


def test_unwritable_archive_reports_error_instead_of_silently_losing_original(api, archive):
    client, requests = api
    archive[0].write_text("This path is a file")
    response = client.post("/api/upload-image", files={"file": ("source.png", PNG)})
    assert response.status_code == 500
    assert "папку исходников" in response.json()["detail"]
    assert not requests


def test_restore_missing_job_or_missing_historical_sources(api):
    client, _ = api
    assert client.post(f"/api/jobs/{JOB}/restore").status_code == 404
    config_store.remember_job({"prompt_id": JOB, "image_count": 1})
    assert client.post(f"/api/jobs/{JOB}/restore").status_code == 409


def test_default_archive_folder_is_inside_ieditor_data(archive):
    _, config_file = archive
    atomic_write_json(config_file, {"ieditor": {"port": 7865}})
    assert config_store.sources_dir() == (config_store.DATA_DIR / "sources").resolve()
