"""Общие части веб-приложений комплекта на FastAPI (этап 6.5 роадмапа аудита).

Imagine и Imagine Pony были написаны «по образцу» друг друга, и несколько
кусков в их бэкендах совпадали дословно. Здесь осталась одна копия:

* ``CachePolicyMiddleware`` / ``CachedStaticFiles`` -- кэш версионированной статики;
* ``static_dir()`` -- каталог статики приложения (и из исходников, и из
  собранного exe, где он лежит под ``sys._MEIPASS``);
* ``register_ui_prefs()`` -- ``GET/PUT /api/ui-prefs``: тема и язык общие с
  остальным комплектом (``shared_theme.py`` / ``shared_language.py``);
* ``mount_common_static()`` -- раздача общих скриптов и палитр по ``/common``.

Ultimate RVC раздаёт ту же статику отдельно: у него своё окружение и
копия нужных файлов Studio в ``rvc_app_src``.

Модуль тянет fastapi/starlette, поэтому импортируют его только бэкенды веб-
приложений, а не код с Qt.
"""

import sys
from pathlib import Path

from fastapi import FastAPI, Response

from .static_cache import CachedStaticFiles, CachePolicyMiddleware

# Compatibility for callers of the old default-only middleware.
NoCacheMiddleware = CachePolicyMiddleware

try:
    # Необязательно: доступно только внутри ComfyUIStudio. Если приложение
    # запущено самостоятельно (venv без остального комплекта), /api/ui-prefs
    # отдаёт {"theme": null, "language": null}, а переключатели темы/языка в
    # интерфейсе остаются чисто локальными (localStorage).
    from comfyui_studio import shared_language, shared_theme
    from comfyui_studio.shared_theme import read_interface_theme, read_studio_motion
except ImportError:  # pragma: no cover - запущено отдельно от Studio
    shared_theme = None  # type: ignore[assignment]
    shared_language = None  # type: ignore[assignment]

    def read_interface_theme():
        return None

    def read_studio_motion():
        return True

#: URL-префикс общей статики; в index.html страниц он пишется ОТНОСИТЕЛЬНО
#: (``common/js/...`` без ведущего «/»), иначе за reverse-proxy Remote
#: (/api/v1/remote/apps/<id>/...) путь уйдёт мимо приложения.
COMMON_STATIC_URL = "/common"


def static_dir(package: str) -> Path:
    """Каталог ``static`` пакета ``comfyui_studio.<package>``.

    Из исходников -- рядом с пакетом; из собранного exe -- под
    ``sys._MEIPASS`` (туда его кладёт ComfyUIStudio.spec). Относительный
    путь вроде ``"static"`` использовать нельзя: он зависит от cwd, а Studio
    запускает приложения из корня проекта, а не из их папок."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "comfyui_studio" / package / "static"
    return Path(__file__).resolve().parent.parent / package / "static"


def mount_common_static(app: FastAPI) -> None:
    """Раздаёт общую статику по ``/common``. Вызывать ДО монтирования ``/``
    (корневой StaticFiles перехватил бы и этот путь)."""
    app.mount(COMMON_STATIC_URL, CachedStaticFiles(directory=static_dir("web_common")), name="common")


def register_ui_prefs(app: FastAPI) -> None:
    """``GET/PUT /api/ui-prefs`` -- тема и язык, общие для всего комплекта.

    Возвращает активное оформление лаунчера и общий язык. PUT сохраняет
    старый контракт для классической палитры и языка. Открытые страницы
    периодически перечитывают значения через js/i18n_engine.js."""

    @app.get("/api/ui-prefs")
    def get_ui_prefs(response: Response):
        response.headers["Cache-Control"] = "no-store"
        modern = read_interface_theme()
        theme = modern or (shared_theme.read_shared_theme() if shared_theme else None)
        language = shared_language.read_shared_language() if shared_language else None
        prefs = {"theme": theme, "language": language}
        if modern:
            prefs["motion"] = read_studio_motion()
        return prefs

    @app.put("/api/ui-prefs")
    def put_ui_prefs(prefs: dict):
        theme = prefs.get("theme")
        language = prefs.get("language")
        if theme and shared_theme and not read_interface_theme():
            shared_theme.write_shared_theme(theme)
        if language and shared_language:
            shared_language.write_shared_language(language)
        return {"ok": True}
