"""Studio chat UI in its own WebEngine profile, separate from original LM Studio."""

import os

from PySide6.QtCore import QTimer
from PySide6.QtWebEngineCore import QWebEngineSettings

from ..core.constants import APP_DIR
from .browser_page import BrowserPage


class LmStudioBrowserPage(BrowserPage):
    PROFILE_NAME = "studio_lm_studio"
    PROFILE_DIR = os.path.join(APP_DIR, "webengine_profile_lm_studio")
    BACK_TEXT = "← Настройки"
    STOP_TEXT = "⏹ Остановить"
    SETTINGS_TOOLTIP = "Вернуться к настройкам, не останавливая LM Studio"
    STOP_TOOLTIP = "Остановить приложение LM Studio"
    LEGACY_RESOURCES = False
    LOAD_ERROR_TEXT = "Не удалось загрузить интерфейс LM Studio. Повторите загрузку страницы."

    def __init__(self, loc=None, parent=None):
        super().__init__(loc, parent)
        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.setInterval(30000)
        self._load_timer.timeout.connect(lambda: self._on_load_finished(False))

    def _load_pending_page(self):
        super()._load_pending_page()
        if self._page is not None:
            settings = self._page.settings()
            settings.setAttribute(QWebEngineSettings.JavascriptCanAccessClipboard, True)
            settings.setAttribute(QWebEngineSettings.JavascriptCanPaste, True)

    def needs_reload(self):
        return self._page is None or self._load_failed

    def load(self, port, *, allow_downloads=False):
        self._load_timer.start()
        super().load(port, allow_downloads=allow_downloads)

    def _on_load_finished(self, ok):
        self._load_timer.stop()
        super()._on_load_finished(ok)

    def unload(self):
        self._load_timer.stop()
        super().unload()
