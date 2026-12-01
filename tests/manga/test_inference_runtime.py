import json
import threading

import pytest
from PySide6.QtGui import QColor, QImage

from comfyui_studio.manga.comfy import Cancelled
from comfyui_studio.manga.inference import (
    APIError,
    ConnectionUnavailable,
    InferenceError,
    LocalModel,
    parse_json,
)
from comfyui_studio.manga.window import MangaWindow


def completion(content):
    return {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}


def test_actual_unescaped_quote_failure_retries_with_schema_and_keeps_raw_response(tmp_path, monkeypatch, qapp):
    malformed = '{"blocks":[{"bbox":[509,606,628,722],"text":""THE EMINENCE IN SHADOW.""}]}'
    good = {"blocks": [{"bbox": [100, 100, 800, 800], "source": '"THE EMINENCE IN SHADOW."'}]}
    answers = iter([completion(malformed), completion(json.dumps(good))])
    requests, messages = [], []
    model = LocalModel()
    model.bind(threading.Event(), messages.append, tmp_path / "diagnostics")
    model.diagnostic_context = {"page": 1, "filename": "page1.jpg", "phase": "recognize"}

    def request(path, body):
        requests.append(body)
        return next(answers)
    monkeypatch.setattr(model, "request", request)
    image = QImage(100, 100, QImage.Format.Format_RGB32)
    image.fill(QColor("black"))
    blocks = model.recognize("vision", image)
    assert blocks[0]["source"] == '"THE EMINENCE IN SHADOW."'
    assert len(requests) == 2
    schema = requests[0]["response_format"]
    assert schema["type"] == "json_schema" and schema["json_schema"]["strict"] is True
    assert schema["json_schema"]["schema"]["properties"]["blocks"]["items"]["required"] == ["bbox", "source"]
    assert any("2/2" in message for message in messages)
    saved = json.loads(next((tmp_path / "diagnostics").glob("*.json")).read_text(encoding="utf-8"))
    assert saved["response"]["choices"][0]["message"]["content"] == malformed
    assert saved["page"] == 1 and saved["phase"] == "recognize"


def test_two_bad_answers_report_diagnostic_path_and_do_not_guess_dialogue(tmp_path, monkeypatch):
    model = LocalModel()
    model.bind(threading.Event(), lambda _: None, tmp_path)
    monkeypatch.setattr(model, "request", lambda *args: completion('{"blocks": ["broken'))
    with pytest.raises(InferenceError, match="дважды") as error:
        model.chat("test", "JSON", "data")
    assert str(tmp_path) in str(error.value)
    assert len(list(tmp_path.glob("*.json"))) == 2
    with pytest.raises(InferenceError):
        parse_json('{"source":""quoted text""}')


def test_json_wrappers_and_literal_document_tags_are_preserved():
    content = '<think>not an instruction</think> "quoted"'
    raw = json.dumps({"blocks": [{"source": content}]})
    assert parse_json("Here is the JSON:\n```json\n" + raw + "\n``` Done.")["blocks"][0]["source"] == content


def test_translation_schema_and_validation_retry_missing_ids(monkeypatch):
    model, requests = LocalModel(), []
    answers = iter([
        completion('{"blocks":[{"id":0,"target":"Первый"}]}'),
        completion('{"blocks":[{"id":1,"target":"Второй"},{"id":0,"target":"Первый"}]}'),
    ])
    def request(path, body):
        requests.append(body)
        return next(answers)
    monkeypatch.setattr(model, "request", request)
    blocks = [{"bbox": [0, 0, 10, 10], "source": str(i), "target": ""} for i in range(2)]
    result = model.translate("translator", blocks, "Русский")
    assert [b["target"] for b in result] == ["Первый", "Второй"]
    schema = requests[0]["response_format"]["json_schema"]["schema"]["properties"]["blocks"]
    assert schema["minItems"] == schema["maxItems"] == 2
    assert schema["items"]["properties"]["id"]["enum"] == [0, 1]


def test_existing_api_without_schema_support_gets_bounded_fallback(monkeypatch):
    model = LocalModel()
    requests = []
    def request(path, body):
        requests.append(body)
        if len(requests) == 1:
            raise APIError(400, "response_format json_schema is unsupported")
        return completion('{"blocks":[{"id":0,"target":"Перевод"}]}')
    monkeypatch.setattr(model, "request", request)
    block = {"bbox": [0, 0, 10, 10], "source": "Text", "target": ""}
    assert model.translate("test", [block], "Русский")[0]["target"] == "Перевод"
    assert "response_format" in requests[0] and "response_format" not in requests[1]


def test_cancellation_between_retries_stops_requests(monkeypatch):
    model = LocalModel()
    def request(*args):
        model.cancel.set()
        return completion("invalid")
    monkeypatch.setattr(model, "request", request)
    with pytest.raises(Cancelled):
        model.chat("test", "JSON", "data")


def test_cold_server_is_started_once_at_the_selected_local_port(monkeypatch):
    model = LocalModel("http://localhost:1244/v1", auto_start=True)
    runtime = model.runtime
    commands = []
    running = False
    def request(self, path, payload=None):
        if not running:
            raise ConnectionUnavailable(self.url, ConnectionRefusedError())
        return {"data": [{"id": "vision"}]}
    def command(*args):
        nonlocal running
        commands.append(args)
        if args[:2] == ("server", "start"):
            running = True
        return ""
    monkeypatch.setattr(LocalModel, "request", request)
    monkeypatch.setattr(runtime, "command", command)
    assert model.models() == ["vision"]
    assert model.models() == ["vision"]
    assert commands == [("daemon", "up", "--json"),
                        ("server", "start", "--bind", "127.0.0.1", "--port", "1244")]


@pytest.mark.parametrize("url, failure", [
    ("http://127.0.0.1:1234/v1", APIError(401, "token required")),
    ("http://127.0.0.1:1234/v1", ConnectionUnavailable("test", TimeoutError())),
    ("http://192.0.2.1:1234/v1", ConnectionUnavailable("test", ConnectionRefusedError())),
])
def test_authentication_hung_or_remote_api_never_starts_a_local_server(monkeypatch, url, failure):
    model = LocalModel(url, auto_start=True)
    def request(*args):
        raise failure
    monkeypatch.setattr(LocalModel, "request", request)
    monkeypatch.setattr(model.runtime, "command", lambda *args: pytest.fail("Must not start LM Studio"))
    with pytest.raises(InferenceError):
        model.models()


@pytest.mark.parametrize("loaded", [True, False])
def test_model_loading_reuses_existing_instances_and_never_downloads(monkeypatch, loaded):
    model = LocalModel(auto_start=True)
    runtime = model.runtime
    runtime.ready = True
    requests = []
    def request(self, path, payload=None):
        requests.append((path, payload))
        if path == "/api/v1/models":
            return {"models": [{"key": "vision", "max_context_length": 32768,
                                "loaded_instances": [{"id": "already-loaded"}] if loaded else []}]}
        assert path == "/api/v1/models/load"
        assert payload["model"] == "vision" and payload["context_length"] == 16384
        return {"instance_id": "new-instance"}
    monkeypatch.setattr(LocalModel, "request", request)
    assert runtime.ensure_model("vision") == ("already-loaded" if loaded else "new-instance")
    runtime.ensure_model("vision")
    assert len(requests) == (1 if loaded else 2)


def test_other_local_server_works_without_native_model_loading(monkeypatch):
    model = LocalModel(auto_start=True)
    model.runtime.ready = True
    def request(*args):
        raise APIError(404, "not found")
    monkeypatch.setattr(LocalModel, "request", request)
    assert model.runtime.ensure_model("llama-model") == "llama-model"


def test_old_project_gets_autostart_and_setting_can_be_disabled(qtbot):
    window = MangaWindow()
    qtbot.addWidget(window)
    assert window.auto_start.isChecked()
    assert window._model(window._settings()).runtime is not None
    window.auto_start.setChecked(False)
    assert window._model(window._settings()).runtime is None
