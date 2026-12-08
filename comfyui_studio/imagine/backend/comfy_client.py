"""
Минимальный HTTP-клиент к ComfyUI.

Сознательно не переиспользует comfy_api.py из ComfyUIStudio напрямую
(этот инструмент собирается и работает отдельно от Studio, см. задачу
пользователя -- "не добавляя пока в основную студию"), но следует тем
же принципам: чистые функции, None/False при сбое сети вместо
исключений наружу, никакой Qt-зависимости. При интеграции в Studio этот
модуль -- первый кандидат на замену вызовами существующего
ComfyAPIClient.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
import uuid

from comfyui_studio.errors import ComfyUIConnectionError, ComfyUIError

# ComfyUIError переехал в comfyui_studio/errors.py (этап R11.1); имя остаётся
# доступным отсюда: main.py и тесты импортируют его из comfy_client.
__all__ = ["ComfyClient", "ComfyUIConnectionError", "ComfyUIError"]


class ComfyClient:
    # НОВОЕ (Remote, этап 3 дорожной карты ComfyUIStudio_Remote_Roadmap.md,
    # "Пошаговый прогресс"): client_id ДОЛЖЕН быть одним и тем же на весь
    # процесс, а не генерироваться заново на каждый ComfyClient(...) (как
    # было раньше -- get_client() в main.py создаёт новый экземпляр на
    # каждый запрос). Это не стилистическая мелочь: ComfyUI запоминает
    # client_id ИЗ ЗАПРОСА POST /prompt, которым конкретное задание было
    # поставлено в очередь, и каждое следующее "progress"/"executing"
    # для этого задания шлёт ТОЛЬКО сокету с ТЕМ ЖЕ client_id (см. подробный
    # разбор в comfyui_studio/launcher/core/comfy_ws.py, докстринг модуля,
    # раздел "ОКОНЧАТЕЛЬНЫЙ ОТВЕТ" -- та же особенность ComfyUI, из-за
    # которой WS-клиент лаунчера НЕ видит эти события для заданий браузера).
    # Значит, единственный способ получать progress для заданий, которые
    # ставит в очередь Imagine, -- держать ОДНО WS-соединение к ComfyUI на
    # весь процесс, открытое с ТЕМ ЖЕ client_id, каким Imagine ставит
    # прompt'ы -- см. progress_forwarder.py. Отсюда -- модульная константа
    # вместо self.client_id = str(uuid.uuid4()) в каждом __init__.
    _PROCESS_CLIENT_ID = str(uuid.uuid4())

    def __init__(self, host: str, port: int, timeout: float = 10.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.client_id = ComfyClient._PROCESS_CLIENT_ID

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    # -- низкоуровневые хелперы -------------------------------------------------

    def _get(self, path: str, timeout: float | None = None):
        url = f"{self.base_url}{path}"
        try:
            with urllib.request.urlopen(url, timeout=timeout or self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.HTTPError, json.JSONDecodeError) as exc:  # ComfyUI ответил, но не тем
            raise ComfyUIError(f"GET {path} failed: {exc}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:  # HTTPError выше: он тоже URLError
            raise ComfyUIConnectionError(f"GET {path} failed: {exc}") from exc

    def _post(self, path: str, payload: dict, timeout: float | None = None):
        url = f"{self.base_url}{path}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, method="POST", headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                body = resp.read()
                return json.loads(body.decode("utf-8")) if body else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="ignore")
            raise ComfyUIError(f"POST {path} -> HTTP {exc.code}: {detail}") from exc
        except json.JSONDecodeError as exc:
            raise ComfyUIError(f"POST {path} failed: {exc}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:  # HTTPError уже обработан выше
            raise ComfyUIConnectionError(f"POST {path} failed: {exc}") from exc

    # -- публичный API ------------------------------------------------------

    def is_alive(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.base_url}/", timeout=1.5):
                return True
        except Exception:
            return False

    def queue_prompt(self, graph: dict) -> str:
        """Отправляет граф на выполнение, возвращает prompt_id."""
        result = self._post("/prompt", {"prompt": graph, "client_id": self.client_id})
        prompt_id = result.get("prompt_id")
        if not prompt_id:
            raise ComfyUIError(f"ComfyUI не вернул prompt_id: {result}")
        return prompt_id

    def get_history(self, prompt_id: str):
        """Запись /history для конкретного задания, или None, если его
        там ещё нет (значит либо выполняется, либо ждёт в очереди)."""
        data = self._get(f"/history/{prompt_id}")
        return data.get(prompt_id)

    def get_recent_history(self, limit: int = 20):
        """НОВОЕ (§Этап 6.5 дорожной карты, живой отчёт: "запустил 3
        генерации в очередь, каждое push-уведомление открывает свою
        изолированную сессию с одной картинкой"). Последние `limit`
        записей /history -- ВСЕ зарегистрированные задания, а не одно
        конкретное (в отличие от get_history() выше) -- используется,
        чтобы показать сразу несколько недавних генераций одним списком
        (см. /api/generate/recent в main.py и initDeepLinkedGeneration()
        в app.js), а не по одной на переход по уведомлению.

        Возвращает [(prompt_id, entry), ...] от НОВЫХ к СТАРЫМ -- сам
        ComfyUI отдаёт /history в порядке завершения (старые первыми,
        обычный dict с сохранением порядка вставки); разворачиваем
        здесь один раз, чтобы вызывающему коду не пришлось помнить об
        этом на каждый вызов."""
        data = self._get(f"/history?max_items={limit}")
        return list(reversed(list(data.items())))

    def get_queue_position(self, prompt_id: str):
        """(is_running, position_in_pending) -- грубая оценка того, где
        сейчас задание, если его ещё нет в /history."""
        return self.get_queue_positions().get(prompt_id, (False, None))

    def get_queue_positions(self) -> dict[str, tuple[bool, int]]:
        """One queue snapshot for multiple IEditor status requests."""
        data = self._get("/queue")
        running = data.get("queue_running", [])
        pending = data.get("queue_pending", [])
        positions: dict[str, tuple[bool, int]] = {}
        for idx, item in enumerate(pending, start=1):
            if len(item) > 1 and isinstance(item[1], str):
                positions.setdefault(item[1], (False, idx))
        for item in running:
            if len(item) > 1 and isinstance(item[1], str):
                positions[item[1]] = True, 0
        return positions

    def interrupt(self) -> None:
        self._post("/interrupt", {})

    def delete_pending(self, prompt_id: str) -> bool:
        running, position = self.get_queue_position(prompt_id)
        if running or position is None:
            return False
        self._post("/queue", {"delete": [prompt_id]})
        running, position = self.get_queue_position(prompt_id)
        return not running and position is None and self.get_history(prompt_id) is None

    def cancel_running(self, prompt_id: str) -> bool:
        running, _position = self.get_queue_position(prompt_id)
        if not running:
            return False
        path = urllib.parse.quote(prompt_id, safe="")
        response = self._post(f"/api/jobs/{path}/cancel", {})
        return isinstance(response, dict) and response.get("cancelled") is True

    def free_memory(self, unload_models: bool = True, free_memory: bool = True) -> None:
        """POST /free -- штатный эндпоинт ComfyUI для выгрузки моделей
        из VRAM/RAM без перезапуска сервера."""
        self._post("/free", {"unload_models": unload_models, "free_memory": free_memory})

    def view_image_url(self, filename: str, subfolder: str, image_type: str) -> str:
        """Прямая ссылка на ComfyUI /view -- используется бэкендом
        только для собственного проксирования (см. main.py:/api/image),
        фронтенд эту ссылку никогда не видит напрямую, чтобы не
        зависеть от того, что порт ComfyUI доступен из браузера
        пользователя (может быть скрыт за localhost-only)."""
        query = urllib.parse.urlencode(
            {"filename": filename, "subfolder": subfolder, "type": image_type}
        )
        return f"{self.base_url}/view?{query}"

    def fetch_image_bytes(self, filename: str, subfolder: str, image_type: str):
        url = self.view_image_url(filename, subfolder, image_type)
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as resp:
                return resp.read(), resp.headers.get("Content-Type", "image/png")
        except urllib.error.HTTPError as exc:  # ComfyUI ответил кодом ошибки
            raise ComfyUIError(f"Не удалось получить изображение: {exc}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ComfyUIConnectionError(f"Не удалось получить изображение: {exc}") from exc

    def get_object_info(self, node_class: str | None = None):
        path = "/object_info"
        if node_class:
            path += f"/{node_class}"
        return self._get(path)

    def get_combo_options(self, node_class: str, input_name: str) -> list[str]:
        """Список значений, которые ComfyUI реально примет для
        COMBO-входа конкретного узла -- источник истины для любого
        поля, где узел сам диктует допустимые строки (aspect_ratio,
        lora_1 и т.п.), вместо захардкоженного в нашем конфиге списка,
        который рассинхронизируется при любом обновлении узла (ровно
        так и произошло с aspect_ratio: набор строк в ResolutionSelector
        отличался от того, что было в config.json, и ComfyUI отклонял
        задание с value_not_in_list -- а со сканированием папки на диске
        для LoRA вышло наоборот: мы отдавали пути с '/', а ComfyUI на
        Windows ждал '\\', и тоже отклонял с value_not_in_list).

        ComfyUI отдаёт COMBO-вход в одном из ДВУХ форматов в
        зависимости от версии:
          - старый: [ [опция1, опция2, ...], {конфиг} ]
          - новый (типизированный): [ "COMBO", {"options": [опция1, ...], ...} ]
        Раньше код всегда брал combo_input[0] как список -- в новом
        формате это строка "COMBO", и при переборе строки в JS каждый
        символ становился отдельным пунктом выпадающего списка (видно
        было как "C O M B O" вместо реальных значений)."""
        node_info = self._node_info(node_class)
        if not isinstance(node_info, dict):
            return []
        try:
            combo_input = node_info["input"]["required"][input_name]
            first = combo_input[0]
            if isinstance(first, list):
                options = first
            elif isinstance(first, str) and isinstance(combo_input[1], dict):
                options = combo_input[1].get("options", [])
            else:
                options = []
            return [o for o in options if isinstance(o, str)]
        except (KeyError, IndexError, TypeError):
            return []

    def _node_info(self, node_class: str):
        try:
            info = self.get_object_info(node_class)
            node_info = info.get(node_class) if isinstance(info, dict) else None
        except ComfyUIError:
            node_info = None
        if isinstance(node_info, dict):
            return node_info
        # Некоторые кастомные узлы не отвечают на точечный
        # /object_info/<class> (404 или пустой/некорректный ответ), но
        # присутствуют в полном дампе /object_info -- пробуем его как
        # запасной путь, прежде чем сдаваться.
        full = self.get_object_info()
        return full.get(node_class) if isinstance(full, dict) else None


# Удобный алиас для progress_forwarder.py -- ему нужен ТОЛЬКО сам
# client_id (для открытия WS-соединения с ComfyUI), без создания целого
# ComfyClient с host/port/timeout (см. докстринг ComfyClient._PROCESS_CLIENT_ID
# про то, почему это значение вообще должно быть одно на процесс).
PROCESS_CLIENT_ID = ComfyClient._PROCESS_CLIENT_ID
