"""Встроенный браузер Ultimate RVC со своим профилем и скачиванием файлов."""

from __future__ import annotations

import os

from PySide6.QtWebEngineCore import QWebEngineProfile

from ..core.constants import APP_DIR
from .browser_page import BrowserPage


class RvcBrowserPage(BrowserPage):
    PROFILE_NAME = "ultimate_rvc"
    PROFILE_DIR = os.path.join(APP_DIR, "webengine_profile_rvc")
    BACK_TEXT = "← Настройки"
    STOP_TEXT = "⏹ Остановить"
    SETTINGS_TOOLTIP = "Вернуться к настройкам, не останавливая Ultimate RVC"
    STOP_TOOLTIP = "Остановить процесс Ultimate RVC"

    LEGACY_RESOURCES = False
    DOWNLOADS_ENABLED = True

    def _on_profile_created(self, profile):
        super()._on_profile_created(profile)
        # БЕЗ HTTP-кэша. Оба режима RVC (приложение Studio и оригинальный
        # Gradio) открываются по ОДНОМУ адресу -- 127.0.0.1:<порт RVC>, то есть
        # это один и тот же origin. С кэшем (по умолчанию он на диске, в
        # папке профиля) Chromium отдавал index.html/JS приложения Studio
        # из кэша, когда по этому адресу уже сидел Gradio, -- открывалось
        # «наше» приложение поверх чужого сервера, которое, естественно, не
        # находило свой API. Кэш чистим и отключаем: страницы локальные,
        # выигрыша от кэша нет.
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
        self._profile_ready = False
        profile.clearHttpCacheCompleted.connect(self._on_cache_cleared)
        profile.clearHttpCache()

    def _on_cache_cleared(self):
        self._profile_ready = True
        self._load_pending_page()
