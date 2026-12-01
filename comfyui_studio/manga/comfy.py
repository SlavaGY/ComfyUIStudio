"""FLUX Klein cleaning via Studio's already tested ComfyUI edit graph."""

import json
import secrets
import time
import urllib.request
import uuid
from urllib.parse import urlsplit

from PySide6.QtCore import Qt

from comfyui_studio.errors import ComfyUIError
from comfyui_studio.ieditor.backend.workflow import build_graph, load_template
from comfyui_studio.imagine.backend.comfy_client import ComfyClient
from comfyui_studio.imagine.backend.workflow import find_output_images

from .errors import Cancelled
from .inference import png_bytes
from .project import decode_image


class KleinCleaner:
    def __init__(self, url, model, encoder, vae, cancel):
        parsed = urlsplit(url)
        if (parsed.scheme != "http" or not parsed.hostname or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment or parsed.username):
            raise ValueError("Укажите адрес ComfyUI, например http://127.0.0.1:8188.")
        self.client = ComfyClient(parsed.hostname, parsed.port or 80, timeout=30)
        self.models = {"75:70": ("unet_name", model), "75:71": ("clip_name", encoder),
                       "75:72": ("vae_name", vae)}
        self.cancel = cancel

    def check(self):
        graph = load_template()
        info = self.client.get_object_info()
        needed = {n["class_type"] for n in graph.values()}
        missing = needed - info.keys()
        if missing:
            raise ValueError("В ComfyUI отсутствуют узлы: " + ", ".join(sorted(missing)))
        for node_id, (field, name) in self.models.items():
            node = graph[node_id]["class_type"]
            if name not in self.client.get_combo_options(node, field):
                raise ValueError(f"ComfyUI не видит модель {name} ({node}).")
        return "Klein: узлы и все три модели доступны."

    def build_graph(self, image_ref):
        graph, _ = build_graph(load_template(), {
            "images": [image_ref], "seed": secrets.randbits(32),
            "prompt": "Remove all printed dialogue, narration, letters and typography from this manga page. "
                      "Leave empty speech bubbles and empty caption boxes. Reconstruct the background "
                      "behind the removed text. Preserve every panel, bubble border, character and drawing. "
                      "Do not add any new text, symbols or letters.",
            "steps": 4, "cfg": 1.0, "megapixels": 2.0, "sampler_name": "euler",
        })
        for node_id, (field, name) in self.models.items():
            graph[node_id]["inputs"][field] = name
        graph["9"]["inputs"]["filename_prefix"] = "MangaStudio/clean"
        return graph

    def upload(self, image):
        name = f"ieditor_{uuid.uuid4().hex}.png"
        boundary = uuid.uuid4().hex
        parts = []
        for key, value in (("subfolder", "ieditor"), ("type", "input"), ("overwrite", "false")):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        parts.extend([
            f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\nContent-Type: image/png\r\n\r\n'.encode(),
            png_bytes(image, 4096), f'\r\n--{boundary}--\r\n'.encode(),
        ])
        request = urllib.request.Request(self.client.base_url + "/upload/image", data=b"".join(parts),
                                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                uploaded = json.loads(response.read())
        except (OSError, ValueError) as error:
            raise ComfyUIError(f"Не удалось загрузить страницу в ComfyUI: {error}") from error
        if not isinstance(uploaded, dict) or uploaded.get("name") != name or uploaded.get("subfolder") != "ieditor":
            raise ValueError("ComfyUI вернул неожиданный путь исходника.")
        return f"ieditor/{name}"

    def clean(self, image):
        self.check()
        if self.cancel.is_set():
            raise Cancelled("Обработка остановлена.")
        graph = self.build_graph(self.upload(image))
        prompt_id = self.client.queue_prompt(graph)
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            if self.cancel.wait(1):
                # Delete only our pending job. Never interrupt somebody else's generation.
                self.client._post("/queue", {"delete": [prompt_id]})
                raise Cancelled("Обработка остановлена. Уже выполняющееся задание ComfyUI может завершиться отдельно.")
            history = self.client.get_history(prompt_id)
            if not history:
                continue
            status = history.get("status", {})
            if status.get("status_str") == "error":
                raise ValueError(f"Ошибка ComfyUI: {status.get('messages', [])}")
            outputs = find_output_images(history)
            if outputs:
                output = outputs[0]
                data, _ = self.client.fetch_image_bytes(output["filename"], output.get("subfolder", ""),
                                                         output.get("type", "output"))
                return decode_image(data).scaled(image.size(), Qt.AspectRatioMode.IgnoreAspectRatio,
                                                  Qt.TransformationMode.SmoothTransformation)
            raise ValueError("ComfyUI завершил задание без изображения.")
        raise TimeoutError(f"ComfyUI не завершил задание {prompt_id} за 30 минут.")
