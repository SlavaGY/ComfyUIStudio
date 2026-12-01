"""Resumable project with an immutable source snapshot and per-page checkpoints."""

import json
import math
import shutil
import zipfile
from pathlib import Path

from PySide6.QtGui import QImage, QImageReader

from comfyui_studio.jsonfile import atomic_write_json

from .archive import inspect_archive

QImageReader.setAllocationLimit(256)
MAX_PIXELS = 40_000_000


def decode_image(data):
    image = QImage.fromData(data)
    if image.isNull() or image.width() * image.height() > MAX_PIXELS:
        raise ValueError("Не удалось прочитать страницу или она больше 40 мегапикселей.")
    return image.convertToFormat(QImage.Format.Format_RGB32)


def validate_blocks(blocks):
    if not isinstance(blocks, list) or len(blocks) > 200:
        raise ValueError("OCR должен вернуть список не более чем из 200 блоков.")
    result = []
    for i, block in enumerate(blocks):
        if not isinstance(block, dict):
            raise ValueError("Некорректный текстовый блок.")
        box = block.get("bbox")
        if (not isinstance(box, list) or len(box) != 4
                or any(isinstance(v, bool) or not isinstance(v, (int, float))
                       or not math.isfinite(v) or not 0 <= v <= 1000 for v in box)
                or box[2] <= box[0] or box[3] <= box[1]):
            raise ValueError(f"Блок {i + 1}: bbox должен быть [x0,y0,x1,y1] в пределах 0…1000.")
        source, target = block.get("source", ""), block.get("target", "")
        if (not isinstance(source, str) or not isinstance(target, str)
                or len(source) > 10000 or len(target) > 10000):
            raise ValueError("Слишком длинный или некорректный текст блока.")
        result.append({"bbox": list(box), "source": source, "target": target})
    return result


class Project:
    def __init__(self, folder, data):
        self.folder, self.data = Path(folder), data

    @property
    def manifest(self):
        return self.folder / "project.json"

    @property
    def source(self):
        return self.folder / "source.cbz"

    @property
    def pages(self):
        return self.data["pages"]

    @classmethod
    def create(cls, source, folder):
        names = inspect_archive(source)
        folder = Path(folder)
        # Never reuse or overwrite an existing project directory.
        folder.mkdir(parents=True, exist_ok=False)
        project = cls(folder, {"version": 1, "title": Path(source).stem,
                              "original_path": str(Path(source).resolve()), "pages": []})
        try:
            shutil.copyfile(source, project.source)
            with zipfile.ZipFile(project.source) as archive:
                for name in names:
                    image = decode_image(archive.read(name))
                    project.pages.append({"name": name, "width": image.width(),
                                          "height": image.height(), "stage": "pending",
                                          "blocks": [], "error": ""})
            (folder / "pages").mkdir()
            project.save()
        except (OSError, ValueError, zipfile.BadZipFile, RuntimeError):
            # Only the directory just created by this function is removed.
            shutil.rmtree(folder)
            raise
        return project

    @classmethod
    def open(cls, manifest):
        manifest = Path(manifest)
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1:
            raise ValueError("Неизвестная версия проекта Manga Studio.")
        project = cls(manifest.parent, data)
        names = inspect_archive(project.source)
        if (not isinstance(data.get("pages"), list)
                or any(not isinstance(p, dict) for p in data["pages"])
                or [p.get("name") for p in data["pages"]] != names):
            raise ValueError("Список страниц проекта не совпадает с исходным CBZ.")
        if (not isinstance(data.get("title"), str) or not data["title"]
                or any(c in data["title"] for c in ('/', '\\', ':'))
                or not isinstance(data.get("original_path"), str)):
            raise ValueError("Некорректное название или путь исходника в проекте.")
        for page in project.pages:
            page["blocks"] = validate_blocks(page.get("blocks"))
            if page.get("stage") not in {"pending", "recognized", "translated", "ready"}:
                raise ValueError("Некорректный этап страницы.")
            if any(type(page.get(k)) is not int or not 0 < page[k] <= MAX_PIXELS
                   for k in ("width", "height")):
                raise ValueError("Некорректный размер страницы.")
            if page["width"] * page["height"] > MAX_PIXELS:
                raise ValueError("Страница проекта больше 40 мегапикселей.")
        return project

    def save(self):
        atomic_write_json(str(self.manifest), self.data)

    def image(self, index):
        with zipfile.ZipFile(self.source) as archive:
            return decode_image(archive.read(self.pages[index]["name"]))

    def output(self, index):
        suffix = Path(self.pages[index]["name"]).suffix.lower()
        return self.folder / "pages" / f"{index:05d}{suffix}"

    def invalidate(self, index):
        page = self.pages[index]
        page["stage"] = "translated" if page["blocks"] and all(
            b["target"].strip() for b in page["blocks"]) else "recognized"
        page["error"] = ""
        page.pop("error_details", None)
        self.save()

    def replacements(self, allow_partial=False):
        unfinished = [i + 1 for i, p in enumerate(self.pages) if p["stage"] != "ready"]
        if unfinished and not allow_partial:
            raise ValueError(f"Не готовы страницы: {', '.join(map(str, unfinished[:20]))}. "
                             "Завершите обработку или разрешите частичный экспорт.")
        if any(self.pages[i]["stage"] == "ready" and self.pages[i]["blocks"]
               and not self.output(i).is_file() for i in range(len(self.pages))):
            raise ValueError("Файл готовой страницы потерян. Повторите вёрстку этой страницы.")
        return {p["name"]: self.output(i) for i, p in enumerate(self.pages)
                if p["stage"] == "ready" and p["blocks"]}
