from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from comfyui_studio.imagine.backend.comfy_client import ComfyClient
from comfyui_studio.job_index import JobIndex, server_id
from comfyui_studio.web_common.queue_actions import (
    cancel_pending_job,
    cancel_running_job,
    was_cancelled,
)


def test_job_ownership_survives_reopen_and_is_scoped_to_server(tmp_path):
    database = tmp_path / "sources.sqlite3"
    first = server_id("localhost", 8188)
    second = server_id("[::1]", 8189)
    original = JobIndex(database)
    original.register(first, "prompt", "imagine")
    original.register(first, "prompt", "ieditor")
    original.register(second, "prompt", "imagine_pony")

    reopened = JobIndex(database)
    assert reopened.sources(server_id("127.0.0.1", 8188), ["prompt", "direct"]) == {"prompt": "imagine"}
    assert reopened.source(second, "prompt") == "imagine_pony"


def test_cancel_only_deletes_a_pending_job_owned_by_the_tool(tmp_path, monkeypatch):
    index = JobIndex(tmp_path / "sources.sqlite3")
    index.register(server_id("localhost", 8188), "imagine-job", "imagine")
    index.register(server_id("localhost", 8188), "editor-job", "ieditor")
    monkeypatch.setattr("comfyui_studio.web_common.queue_actions.JobIndex", lambda: index)
    client = ComfyClient("localhost", 8188)
    client._get = Mock(side_effect=[
        {"queue_running": [[1, "other"]], "queue_pending": [[2, "imagine-job"]]},
        {"queue_running": [[1, "other"]], "queue_pending": []},
        {},
    ])
    client._post = Mock()

    with pytest.raises(HTTPException, match="404"):
        cancel_pending_job(client, "editor-job", "imagine")
    assert cancel_pending_job(client, "imagine-job", "imagine") == {"state": "cancelled"}
    client._post.assert_called_once_with("/queue", {"delete": ["imagine-job"]})
    assert was_cancelled(client, "imagine-job", "imagine")
    assert not was_cancelled(client, "imagine-job", "ieditor")


def test_cancel_refuses_running_job_and_detects_a_race(monkeypatch, tmp_path):
    index = JobIndex(tmp_path / "sources.sqlite3")
    index.register(server_id("localhost", 8188), "job", "imagine")
    monkeypatch.setattr("comfyui_studio.web_common.queue_actions.JobIndex", lambda: index)
    client = ComfyClient("localhost", 8188)
    client._post = Mock()
    running = {"queue_running": [[1, "job"]], "queue_pending": []}
    client._get = Mock(return_value=running)
    with pytest.raises(HTTPException, match="409"):
        cancel_pending_job(client, "job", "imagine")
    client._post.assert_not_called()

    client._get = Mock(side_effect=[{"queue_running": [], "queue_pending": [[1, "job"]]}, running])
    with pytest.raises(HTTPException, match="409"):
        cancel_pending_job(client, "job", "imagine")
    client._post.assert_called_once_with("/queue", {"delete": ["job"]})


def test_running_cancellation_only_uses_the_addressed_api(tmp_path, monkeypatch):
    from comfyui_studio.errors import ComfyUIError

    index = JobIndex(tmp_path / "sources.sqlite3")
    index.register(server_id("localhost", 8188), "owned", "imagine")
    monkeypatch.setattr("comfyui_studio.web_common.queue_actions.JobIndex", lambda: index)
    client = ComfyClient("localhost", 8188)
    client._get = Mock(return_value={"queue_running": [[1, "owned"], [2, "foreign"]], "queue_pending": []})
    client._post = Mock(return_value={"cancelled": True})

    with pytest.raises(HTTPException, match="404"):
        cancel_running_job(client, "foreign", "imagine")
    assert cancel_running_job(client, "owned", "imagine") == {"state": "interrupting"}
    client._post.assert_called_once_with("/api/jobs/owned/cancel", {})

    client._post = Mock(side_effect=ComfyUIError("HTTP 404"))
    with pytest.raises(HTTPException, match="502"):
        cancel_running_job(client, "owned", "imagine")
    client._post.assert_called_once_with("/api/jobs/owned/cancel", {})
