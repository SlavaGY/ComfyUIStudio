"""Exercise the form/upload/queue/result contract without starting GPU jobs."""

from threading import Event
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient

from comfyui_studio.ieditor.backend import config_store, main
from comfyui_studio.imagine.backend.comfy_client import ComfyUIError
from comfyui_studio.jsonfile import UNREADABLE, JsonLoad

IMAGE = "ieditor/ieditor_" + "a" * 32 + ".png"
JOB = "00000000-0000-4000-8000-000000000001"
OLDER_JOBS = [
    {"prompt_id": "00000000-0000-4000-8000-000000000002", "prompt": "Older prompt"},
    {"prompt_id": "00000000-0000-4000-8000-000000000003", "prompt": "Oldest prompt"},
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "DATA_DIR", tmp_path)
    comfy = MagicMock()
    comfy.host, comfy.port = "127.0.0.1", 8188
    comfy.queue_prompt.return_value = JOB
    comfy.get_history.return_value = None
    comfy.get_queue_position.return_value = (True, 0)
    comfy.base_url = "http://127.0.0.1:8188"
    monkeypatch.setattr(main, "get_client", lambda *args, **kwargs: comfy)
    with TestClient(main.app) as client:
        yield client, comfy


def generate(client):
    return client.post("/api/generate", json={
        "prompt": "Make the cup blue", "images": [IMAGE], "seed": 42, "randomize_seed": False,
    })


def submit(client):
    response = generate(client)
    assert response.status_code == 200, response.text
    return response.json()


def test_queue_then_result_survives_comfy_history_eviction(env):
    client, comfy = env
    job = submit(client)
    assert job["seed"] == 42
    comfy.get_history.return_value = {
        "status": {"status_str": "success", "completed": True},
        "outputs": {"9": {"images": [{"filename": "edit & 1.png", "subfolder": "IEditor", "type": "output"}]}},
    }
    result = client.get(f"/api/generate/{JOB}/status").json()
    assert result["state"] == "done"
    assert "edit+%26+1.png" in result["images"][0]["url"]
    comfy.get_history.side_effect = ComfyUIError("server restarted")
    assert client.get(f"/api/generate/{JOB}/status").json() == result
    assert client.get("/api/jobs").json()["jobs"][0]["result"] == result


def test_execution_error_is_reported_even_with_partial_image_output(env):
    client, comfy = env
    submit(client)
    comfy.get_history.return_value = {
        "status": {"status_str": "error", "completed": False, "messages": [["execution_error", {"exception_message": "CUDA out of memory"}]]},
        "outputs": {"9": {"images": [{"filename": "partial.png"}]}},
    }
    result = client.get(f"/api/generate/{JOB}/status").json()
    assert result["state"] == "error" and result["error"] == "CUDA out of memory"


@pytest.mark.parametrize("body", [
    {"prompt": "test", "images": []},
    {"prompt": " ", "images": [IMAGE]},
    {"prompt": "test", "images": ["../private.png"]},
    {"prompt": "test", "images": [IMAGE], "steps": 0},
])
def test_invalid_request_never_reaches_comfy(env, body):
    client, comfy = env
    assert client.post("/api/generate", json=body).status_code in (400, 422)
    comfy.queue_prompt.assert_not_called()


def test_unknown_jobs_are_not_claimed_from_another_apps_comfy_history(env):
    client, comfy = env
    assert client.get(f"/api/generate/{JOB}/status").json() == {"state": "unknown"}
    assert client.get(f"/api/jobs/{JOB}").json() == {"detail": {"code": "ieditor_job_not_found"}}
    assert client.post(f"/api/jobs/{JOB}/restore").status_code == 404
    assert client.post(f"/api/generate/{JOB}/interrupt").status_code == 404
    comfy.get_history.assert_not_called()
    comfy._post.assert_not_called()


def test_status_reuses_the_history_snapshot_and_detects_replacement(env, monkeypatch, tmp_path):
    client, comfy = env
    path = tmp_path / "jobs.json"
    first = {"state": "done", "images": [{"filename": "first.png"}]}
    second = {"state": "done", "images": [{"filename": "other.png"}]}
    config_store.atomic_write_json(path, [{"prompt_id": JOB, "result": first}])
    load = MagicMock(wraps=config_store.load_json)
    monkeypatch.setattr(config_store, "load_json", load)
    status_url = f"/api/generate/{JOB}/status"

    assert client.get("/api/jobs").json()["jobs"][0]["result"] == first
    assert client.get(status_url).json() == first
    assert client.get(status_url).json() == first
    load.assert_called_once_with(path, expected_type=list)

    config_store.atomic_write_json(path, [{"prompt_id": JOB, "result": second}])
    assert client.get(status_url).json() == second
    assert load.call_count == 2
    comfy.get_history.assert_not_called()


def test_unreadable_history_blocks_generation_and_keeps_last_snapshot(env, monkeypatch, tmp_path):
    client, comfy = env
    path = tmp_path / "jobs.json"
    config_store.atomic_write_json(path, OLDER_JOBS)
    assert client.get("/api/jobs").json()["jobs"] == OLDER_JOBS
    read = config_store.load_json
    read_attempts = []

    def unreadable(candidate, **kwargs):
        if candidate == path:
            read_attempts.append(candidate)
            return JsonLoad(None, UNREADABLE, "busy")
        return read(candidate, **kwargs)

    with monkeypatch.context() as inaccessible:
        inaccessible.setattr(config_store, "load_json", unreadable)
        refused = generate(client)
        assert refused.status_code == 503
        assert refused.json()["detail"]["history"]["status"] == "unreadable"
        assert len(read_attempts) == 3
        stale = client.get("/api/jobs").json()
        assert stale["jobs"] == OLDER_JOBS
        assert stale["history"]["stale"] is True
        assert stale["history"]["snapshot_at"] > 0
        comfy.queue_prompt.assert_not_called()

    submitted = submit(client)
    assert config_store.load_json(path, expected_type=list).data == [submitted, *OLDER_JOBS]
    assert config_store.load_json(tmp_path / "jobs.json.bak", expected_type=list).data == OLDER_JOBS
    assert client.get("/api/jobs/health").json()["status"] == "ok"
    comfy.queue_prompt.assert_called_once()


@pytest.mark.parametrize("truncated", [None, b'[{"prompt_id":'])
def test_recovery_requires_confirmation_and_preserves_a_corrupt_archive(env, tmp_path, truncated):
    client, comfy = env
    path = tmp_path / "jobs.json"
    backup = tmp_path / "jobs.json.bak"
    config_store.atomic_write_json(backup, OLDER_JOBS)
    if truncated is not None:
        path.write_bytes(truncated)

    status = "corrupt" if truncated is not None else "missing"
    stale = client.get("/api/jobs").json()
    assert stale["jobs"] == OLDER_JOBS
    assert stale["history"]["status"] == status
    assert stale["history"]["backup_available"] is True
    assert stale["history"]["stale"] is True
    assert generate(client).status_code == 503
    comfy.queue_prompt.assert_not_called()
    assert not list(tmp_path.glob("jobs.json.corrupt-*"))
    if truncated is not None:
        assert path.read_bytes() == truncated
    else:
        assert not path.exists()

    recovered = client.post("/api/jobs/recover")
    assert recovered.status_code == 200
    assert recovered.json()["jobs"] == OLDER_JOBS
    assert recovered.json()["history"]["status"] == "ok"
    assert recovered.json()["history"]["stale"] is False
    if truncated is not None:
        preserved, = tmp_path.glob("jobs.json.corrupt-*")
        assert preserved.read_bytes() == truncated
    assert client.post("/api/jobs/recover").status_code == 409
    assert config_store.load_json(backup, expected_type=list).data == OLDER_JOBS
    assert config_store.load_json(path, expected_type=list).data == OLDER_JOBS


def test_restore_keeps_the_newest_verified_snapshot_and_rejects_an_invalid_backup(env, tmp_path):
    client, _comfy = env
    path = tmp_path / "jobs.json"
    backup = tmp_path / "jobs.json.bak"
    completed = {**OLDER_JOBS[0], "result": {"state": "done", "images": [{"filename": "latest.png"}]}}
    config_store.atomic_write_json(path, [completed, OLDER_JOBS[1]])
    assert client.get(f"/api/jobs/{completed['prompt_id']}").json() == completed
    broken = b"[broken"
    path.write_bytes(broken)
    config_store.atomic_write_json(backup, [None])
    assert client.get("/api/jobs/health").json()["backup_available"] is False
    assert client.post("/api/jobs/recover").status_code == 409
    assert path.read_bytes() == broken

    config_store.atomic_write_json(backup, OLDER_JOBS)
    restored = client.post("/api/jobs/recover").json()
    assert restored["jobs"] == [completed, OLDER_JOBS[1]]


def test_accepted_job_and_early_result_survive_until_automatic_write_retry(env, monkeypatch, tmp_path):
    client, comfy = env
    path = tmp_path / "jobs.json"
    backup = tmp_path / "jobs.json.bak"
    write = config_store.atomic_write_json
    write(path, OLDER_JOBS)
    failed = Event()
    persisted = Event()

    def queue(_graph):
        failed.set()
        return JOB

    def storage(candidate, data, **kwargs):
        if failed.is_set() and candidate == path:
            raise PermissionError("drive unavailable after submission")
        write(candidate, data, **kwargs)
        if candidate == path:
            persisted.set()

    comfy.queue_prompt.side_effect = queue
    monkeypatch.setattr(config_store, "atomic_write_json", storage)
    submitted = submit(client)
    assert submitted["prompt_id"] == JOB and submitted["persistence_pending"] is True
    assert client.get(f"/api/jobs/{JOB}").json() == submitted
    status_url = f"/api/generate/{JOB}/status"
    assert client.get(status_url).json() == {"state": "running", "persistence_pending": True}
    assert client.get("/api/jobs/health").json()["persistence_pending"] is True
    assert config_store.load_json(path, expected_type=list).data == OLDER_JOBS

    comfy.get_history.return_value = {
        "status": {"status_str": "success", "completed": True},
        "outputs": {"9": {"images": [{"filename": "done.png", "subfolder": "IEditor", "type": "output"}]}},
    }
    pending = client.get(status_url).json()
    assert pending["state"] == "done" and pending.pop("persistence_pending") is True
    comfy.get_history.side_effect = ComfyUIError("result already evicted")
    assert client.get(status_url).json() == {**pending, "persistence_pending": True}
    failed.clear()
    assert persisted.wait(6), "IEditor did not retry the accepted job write"

    assert client.get(status_url).json() == pending
    history = client.get("/api/jobs").json()
    assert [job["prompt_id"] for job in history["jobs"]] == [JOB, *(job["prompt_id"] for job in OLDER_JOBS)]
    assert history["jobs"][0]["result"] == pending
    assert history["history"]["status"] == "ok"
    assert history["history"]["persistence_pending"] is False
    assert config_store.load_json(backup, expected_type=list).data == OLDER_JOBS
    comfy.queue_prompt.assert_called_once()


def test_upload_reuses_content_addressed_input_across_filenames(env, monkeypatch):
    client, _ = env
    captured = []

    def handler(request):
        payload = request.read()
        captured.append(payload)
        assert request.url.path == "/upload/image"
        assert b'name="subfolder"\r\n\r\nieditor' in payload
        assert b'name="overwrite"\r\n\r\ntrue' in payload
        name = payload.split(b'filename="', 1)[1].split(b'"', 1)[0].decode()
        return httpx.Response(200, json={"name": name, "subfolder": "ieditor", "type": "input"})

    original = httpx.Client
    monkeypatch.setattr(main.httpx, "Client", lambda **kwargs: original(transport=httpx.MockTransport(handler)))
    content = b"\x89PNG\r\n\x1a\n" + b"a" * 20
    result = client.post("/api/upload-image", files={"file": ("untrusted-name.txt", content)})
    assert result.status_code == 200, result.text
    assert result.json()["image"].startswith("ieditor/ieditor_")
    assert result.json()["image"].endswith(".png")
    again = client.post("/api/upload-image", files={"file": ("renamed.png", content)})
    assert again.json() == result.json()
    different = client.post("/api/upload-image", files={"file": ("renamed.png", content + b"different")})
    assert different.json()["image"] != result.json()["image"]
    assert len(captured) == 3


def test_job_log_keeps_inputs_and_effective_parameters_independently_of_form(env):
    client, _ = env
    job = submit(client)
    assert job["input_images"] == [IMAGE]
    assert job["parameters"]["seed"] == 42
    assert job["parameters"]["steps"] == 4
    assert job["parameters"]["model"]
    client.put("/api/state", json={"prompt": "Another prompt", "images": []})
    saved = client.get("/api/jobs").json()["jobs"][0]
    assert saved == job
    assert saved["prompt"] == "Make the cup blue"


def test_history_does_not_discard_previous_days_after_thirty_jobs(env):
    client, _ = env
    for index in range(40):
        config_store.remember_job({"prompt_id": str(index), "created_at": index * 86400})
    saved = client.get("/api/jobs").json()["jobs"]
    assert len(saved) == 40
    assert saved[-1]["prompt_id"] == "0"


def test_non_image_is_rejected(env):
    client, _ = env
    result = client.post("/api/upload-image", files={"file": ("fake.png", b"plain text")})
    assert result.status_code == 400


def test_cancel_targets_only_this_apps_running_job(env):
    client, comfy = env
    assert client.post(f"/api/generate/{JOB}/interrupt").status_code == 404
    comfy._post.assert_not_called()
    submit(client)
    assert client.post(f"/api/generate/{JOB}/interrupt").status_code == 200
    comfy._post.assert_called_once_with("/interrupt", {"prompt_id": JOB})


def test_cancel_pending_job_does_not_interrupt_someone_else(env):
    client, comfy = env
    submit(client)
    comfy.get_queue_position.return_value = (False, 2)
    assert client.post(f"/api/generate/{JOB}/interrupt").status_code == 200
    comfy._post.assert_called_once_with("/queue", {"delete": [JOB]})
    assert client.get(f"/api/generate/{JOB}/status").json()["state"] == "cancelled"


def test_completed_job_is_not_relabelled_cancelled_by_late_stop(env):
    client, comfy = env
    submit(client)
    comfy.get_queue_position.return_value = (False, None)
    comfy.get_history.return_value = {
        "status": {"status_str": "success", "completed": True},
        "outputs": {"9": {"images": [{"filename": "done.png", "type": "output"}]}},
    }
    assert client.post(f"/api/generate/{JOB}/interrupt").json()["state"] == "done"
    comfy._post.assert_not_called()


def test_state_and_static_assets(env):
    client, _ = env
    assert client.put("/api/state", json={"prompt": "Saved prompt", "images": [IMAGE]}).status_code == 200
    assert client.get("/api/state").json()["prompt"] == "Saved prompt"
    for url in ("/", "/css/editor.css", "/js/app.js", "/studio-style/css/style.css", "/studio-style/css/themes.css", "/common/js/i18n_engine.js"):
        assert client.get(url).status_code == 200, url
