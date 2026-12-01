"""Start the installed local LM Studio engine and load selected models.

No downloads, global configuration changes, or restarts of an existing API.
An external OpenAI-compatible server remains usable without the LM Studio CLI.
"""

import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from .inference import APIError, ConnectionUnavailable, InferenceError, LocalModel


class LMStudioRuntime:
    def __init__(self, client, cli_path=""):
        self.client, self.cli_path = client, cli_path
        self.address = urlsplit(client.url)
        self.local = (self.address.scheme == "http" and self.address.hostname in {"127.0.0.1", "localhost"}
                      and self.address.path.rstrip("/") == "/v1")
        self.ready = False
        self.prepared = {}
        self.started_server = False
        self.loaded_models = set()

    def command(self, *args):
        cli = self.cli_path or str(Path.home() / ".lmstudio" / "bin" / ("lms.exe" if sys.platform == "win32" else "lms"))
        if not Path(cli).is_file():
            cli = shutil.which(cli) or ""
        if not cli:
            raise InferenceError("Не найден CLI LM Studio. Укажите путь к lms.exe в настройках Manga Studio.")
        self.client.check_cancel()
        try:
            with subprocess.Popen([cli, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  encoding="utf-8", errors="replace",
                                  creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0) as process:
                deadline = time.monotonic() + 90
                while True:
                    try:
                        output, _ = process.communicate(timeout=0.2)
                        break
                    except subprocess.TimeoutExpired:
                        if self.client.cancel.is_set() or time.monotonic() >= deadline:
                            process.terminate()
                            process.communicate(timeout=5)
                            self.client.check_cancel()
                            raise InferenceError("LM Studio не завершил запуск за 90 секунд.")
                if process.returncode:
                    raise InferenceError("Ошибка запуска LM Studio: " + output[-2000:])
                return output
        except (OSError, subprocess.TimeoutExpired) as error:
            raise InferenceError(f"Не удалось запустить CLI LM Studio: {error}") from error

    def ensure_server(self):
        if self.ready:
            return
        probe = LocalModel(self.client.url, self.client.token, timeout=3)
        self.client.check_cancel()
        try:
            probe.request("/models")
        except ConnectionUnavailable as error:
            if not self.local or not error.refused:
                raise
            self.client.report("Запускаю LM Studio и локальный API…")
            # Explicit daemon up handles desktop-only and headless installs.
            self.command("daemon", "up", "--json")
            self.client.check_cancel()
            self.command("server", "start", "--bind", "127.0.0.1", "--port", str(self.address.port or 80))
            self.started_server = True
            deadline = time.monotonic() + 30
            while True:
                self.client.check_cancel()
                try:
                    probe.request("/models")
                    break
                except ConnectionUnavailable:
                    if time.monotonic() >= deadline:
                        raise InferenceError("Сервер LM Studio запущен, но API не отвечает.") from None
                    self.client.cancel.wait(0.3)
        self.ready = True
        self.client.report("Локальный API моделей готов.")

    def ensure_model(self, model):
        self.ensure_server()
        self.client.check_cancel()
        if model in self.prepared:
            return self.prepared[model]
        if not self.local:
            return model
        native = LocalModel(f"{self.address.scheme}://{self.address.netloc}", self.client.token, timeout=180)
        try:
            catalog = native.request("/api/v1/models")
        except APIError as error:
            if error.status in {404, 405}:
                # A different local server (or old LM Studio) manages loading itself.
                self.prepared[model] = model
                return model
            raise
        models = catalog.get("models")
        if not isinstance(models, list):
            raise InferenceError("LM Studio не вернул каталог установленных моделей.")
        entry = next((item for item in models if isinstance(item, dict) and (
            item.get("key") == model or any(instance.get("id") == model for instance in item.get("loaded_instances", []))
        )), None)
        if not entry:
            raise InferenceError(f"Модель «{model}» не найдена в LM Studio. Обновите список и выберите установленную модель.")
        instances = entry.get("loaded_instances", [])
        if instances:
            instance = next((item for item in instances if item.get("id") == model), instances[0])
            identifier = instance["id"]
        else:
            self.client.report(f"Загружаю модель {model}…")
            maximum = entry.get("max_context_length")
            context = min(16384, maximum) if type(maximum) is int and maximum > 0 else 16384
            loaded = native.request("/api/v1/models/load", {
                "model": entry["key"], "context_length": context, "flash_attention": True,
                "eval_batch_size": 128, "offload_kv_cache_to_gpu": False,
            })
            identifier = loaded.get("instance_id")
            if not isinstance(identifier, str) or not identifier:
                raise InferenceError("LM Studio не подтвердил загрузку модели.")
            self.loaded_models.add(identifier)
        self.client.check_cancel()
        self.prepared[model] = identifier
        return identifier
