import uuid
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from comfyui_studio.ieditor.backend import config_store, history_archive, main
from comfyui_studio.imagine.backend.comfy_client import ComfyUIError


def job_id(number):
    return str(uuid.UUID(int=number))


def job(number, when=1700000000, **extra):
    return {
        "prompt_id": job_id(number),
        "created_at": when,
        "prompt": "X" * 230 + (" старый Промпт" if number == 1 else ""),
        "image_count": 1,
        "result": {"state": "done", "images": [{"filename": f"{number}.png"}, {"filename": "other.png"}]},
        **extra,
    }


@pytest.fixture(params=["json", "sqlite"])
def backend(request, tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "DATA_DIR", tmp_path)
    if request.param == "sqlite":
        monkeypatch.setattr(history_archive, "SQLITE_THRESHOLD", 1)

    def install(rows):
        config_store.atomic_write_json(tmp_path / "jobs.json", rows)
        config_store.check_history_writable()
        assert (tmp_path / "jobs.sqlite3").is_file() == (request.param == "sqlite")

    with TestClient(main.app) as client:
        yield client, install


def test_stable_cursor_and_full_archive_search(backend):
    client, install = backend
    records = [job(index, when=1700000000 + index // 10) for index in range(1, 81)]
    install(records)
    first = client.get("/api/jobs/page")
    assert first.status_code == 200
    page = first.json()
    assert len(page["jobs"]) == 50 and page["next_cursor"]
    assert len(page["jobs"][0]["prompt"]) == 120
    assert len(page["jobs"][0]["result"]["images"]) == 1
    config_store.remember_job(job(81, when=1700000008))
    second = client.get("/api/jobs/page", params={"cursor": page["next_cursor"]}).json()
    assert len(second["jobs"]) == 30 and second["next_cursor"] is None
    assert [row["prompt_id"] for row in page["jobs"] + second["jobs"]] == [
        job_id(index) for index in range(80, 0, -1)
    ]

    search = client.get("/api/jobs/page", params={"q": "ПРОМПТ"}).json()
    assert [row["prompt_id"] for row in search["jobs"]] == [job_id(1)]
    point = client.get(f"/api/jobs/{job_id(1)}").json()
    assert point == records[0]
    assert len(client.get("/api/jobs").json()["jobs"]) == 81
    assert client.get("/api/jobs/page", params={"cursor": "$$"}).status_code == 422
    assert client.get("/api/jobs/page", params={"limit": 51}).status_code == 422
    assert client.get("/api/jobs/page", params={"tz": "../../existing"}).status_code == 422


def test_calendar_and_date_filter_use_local_midnight_with_daylight_saving(backend):
    client, install = backend
    install([
        job(1, when=1710046780),  # Mar 09 23:59 in New York
        job(2, when=1710046800),  # Mar 10 00:00
        job(3, when=1710129599),  # Mar 10 23:59
        job(4, when=1710129600),  # Mar 11 00:00
        job(5, when=None),
    ])
    tz = {"tz": "America/New_York"}
    calendar = client.get("/api/jobs/calendar", params=tz).json()
    assert calendar == {
        "days": [
            {"date": "2024-03-11", "count": 1},
            {"date": "2024-03-10", "count": 2},
            {"date": "2024-03-09", "count": 1},
            {"date": "undated", "count": 1},
        ],
        "total": 5,
    }
    page = client.get("/api/jobs/page", params={"date": "2024-03-10", **tz}).json()
    assert [row["prompt_id"] for row in page["jobs"]] == [job_id(3), job_id(2)]
    undated = client.get("/api/jobs/page", params={"date": "undated", **tz}).json()
    assert [row["prompt_id"] for row in undated["jobs"]] == [job_id(5)]
    assert undated["jobs"][0]["created_at"] is None


def test_active_status_batch_looks_up_queue_once_and_preserves_known_results(backend, monkeypatch):
    client, install = backend
    install([job(1), job(2, result=None), job(3, result=None), job(4, result=None)])
    comfy = MagicMock()
    comfy.get_queue_positions.return_value = {job_id(2): (True, 0), job_id(3): (False, 1)}
    comfy.get_history.return_value = {
        "status": {"status_str": "error", "completed": False},
    }
    monkeypatch.setattr(main, "get_client", lambda: comfy)
    assert {row["prompt_id"] for row in client.get("/api/jobs/active").json()["jobs"]} == {
        job_id(2), job_id(3), job_id(4),
    }
    batch = client.post("/api/jobs/status", json={"prompt_ids": [job_id(i) for i in range(1, 6)]})
    statuses = batch.json()["statuses"]
    assert statuses[job_id(1)] == job(1)["result"]
    assert statuses[job_id(2)] == {"state": "running"}
    assert statuses[job_id(3)] == {"state": "pending", "queue_position": 1}
    assert statuses[job_id(4)]["state"] == "error"
    assert statuses[job_id(5)] == {"state": "unknown"}
    comfy.get_queue_positions.assert_called_once_with()
    comfy.get_history.assert_called_once_with(job_id(4))
    assert client.get(f"/api/jobs/{job_id(4)}").json()["result"] == statuses[job_id(4)]
    comfy.get_queue_positions.side_effect = ComfyUIError("offline")
    batch = client.post("/api/jobs/status", json={"prompt_ids": [job_id(1), job_id(2)]})
    statuses = batch.json()["statuses"]
    assert statuses[job_id(1)] == job(1)["result"]
    assert statuses[job_id(2)] == {"state": "unavailable"}


def test_storage_tombstones_are_reversible_and_never_hide_active_jobs(backend):
    client, install = backend
    first = job(1)
    install([first, job(2, result=None), job(3)])
    assert config_store.set_job_deleted(job_id(2), 500.0) == "active"
    assert config_store.set_job_deleted(job_id(10), 500.0) == "not_found"
    assert config_store.set_job_deleted(job_id(1), 500.0) == "ok"
    assert config_store.set_job_deleted(job_id(1), 503.0) == "ok"
    inventory = {row["prompt_id"]: row for row in config_store.storage_history()["jobs"]}
    assert inventory[job_id(1)] == {**first, "deleted_at": 500.0}
    assert client.get(f"/api/jobs/{job_id(1)}").status_code == 404
    assert {row["prompt_id"] for row in client.get("/api/jobs").json()["jobs"]} == {job_id(2), job_id(3)}
    assert {row["prompt_id"] for row in client.get("/api/jobs/page").json()["jobs"]} == {job_id(2), job_id(3)}
    assert client.get("/api/jobs/calendar").json()["total"] == 2
    assert config_store.set_job_deleted(job_id(1), None) == "ok"
    assert client.get(f"/api/jobs/{job_id(1)}").json() == first


def test_sqlite_import_is_repeatable_and_keeps_source_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(config_store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(history_archive, "SQLITE_THRESHOLD", 2)
    original = [job(1), job(2, result=None)]
    source = tmp_path / "jobs.json"
    config_store.atomic_write_json(source, original)
    original_bytes = source.read_bytes()
    config_store.check_history_writable()
    sqlite = history_archive.HistoryDatabase(tmp_path / "jobs.sqlite3")
    assert sqlite.marker.is_file()
    assert sqlite.checked_backup().get(job_id(1)) == original[0]
    updated = {"state": "error", "images": []}
    assert config_store.save_result(job_id(2), updated) == updated
    sqlite.initialize(original)
    assert sqlite.get(job_id(2))["result"] == updated
    assert source.read_bytes() == original_bytes
    assert len(sqlite.lists()) == len(original)

    sqlite.create_backup()
    sqlite.path.unlink()
    health = config_store.job_history_health()
    assert health["status"] == "missing" and health["backup_available"] is True
    with pytest.raises(config_store.HistoryUnavailable):
        config_store.check_history_writable()
    config_store.recover_history()
    assert config_store.job_history_health()["status"] == "ok"
    assert config_store.get_job(job_id(2))["result"] == updated
    assert source.read_bytes() == original_bytes
