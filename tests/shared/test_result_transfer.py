import io
from contextlib import contextmanager
from unittest.mock import Mock

import pytest

from comfyui_studio import result_transfer
from comfyui_studio.imagine.backend.comfy_client import ComfyClient
from comfyui_studio.job_index import JobIndex, server_id
from comfyui_studio.promptvault.core.parser import parse_generation_data

JOB = "55ceebc8-5dd4-4aeb-b4b2-a0fbc23a8fee"


@pytest.fixture
def client(monkeypatch, tmp_path):
    index = JobIndex(tmp_path / "jobs.db")
    index.register(server_id("localhost", 8188), JOB, "imagine")
    monkeypatch.setattr(result_transfer, "JobIndex", lambda: index)
    client = ComfyClient("localhost", 8188)
    client.get_history = Mock(return_value={
        "prompt": [0, JOB, {"220": {"inputs": {"text": "Test prompt"}}}],
        "outputs": {"1": {
            "images": [{"filename": f"{number}.png", "subfolder": "batch"} for number in range(4)],
        }},
    })
    return client


def test_selected_output_is_copied_with_promptvault_metadata_and_deduplicated(client, tmp_path, monkeypatch):
    selected = result_transfer.select_result(client, "imagine", JOB, 2)
    assert selected.view_url.endswith("/view?filename=2.png&subfolder=batch&type=output")
    calls = []

    @contextmanager
    def fetch(result):
        calls.append(result)
        yield io.BytesIO(b"\x89PNG\r\n\x1a\nthird output")

    monkeypatch.setattr(result_transfer, "fetch_result", fetch)
    record = result_transfer.save_to_promptvault(selected, tmp_path / "vault")
    assert result_transfer.save_to_promptvault(selected, tmp_path / "vault") == record
    assert calls == [selected]
    reopened = parse_generation_data(record)
    assert reopened["positive"] == "Test prompt"
    assert reopened["extra_data"]["output_index"] == 2
    assert (record.parent / reopened["images"][0]["file"]).read_bytes().endswith(b"third output")


def test_transfer_rejects_another_tool_before_checking_comfy_history(client):
    with pytest.raises(result_transfer.ResultTransferError, match="unowned"):
        result_transfer.select_result(client, "imagine_pony", JOB, 2)
    client.get_history.assert_not_called()


@pytest.mark.parametrize("filename,subfolder,error", [
    ("3.png", "..", "invalid"),
    ("https://example.com/image.png", "", "invalid"),
    ("image.png", "C:\\Users", "invalid"),
])
def test_transfer_only_accepts_validated_output_paths(client, filename, subfolder, error):
    entry = client.get_history.return_value
    entry["outputs"]["1"]["images"][2].update(filename=filename, subfolder=subfolder)
    with pytest.raises(result_transfer.ResultTransferError, match=error):
        result_transfer.select_result(client, "imagine", JOB, 2)


def test_transfer_reports_a_missing_completion_or_output(client):
    with pytest.raises(result_transfer.ResultTransferError, match="missing"):
        result_transfer.select_result(client, "imagine", JOB, 4)
    client.get_history.return_value = None
    with pytest.raises(result_transfer.ResultTransferError, match="missing"):
        result_transfer.select_result(client, "imagine", JOB, 2)
