"""Встроенный WebEngine-браузер ComfyUI и панель ресурсов."""

import json
import os

from PySide6.QtCore import QObject, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPalette
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ...studio_appearance import LEGACY, interface_mode
from ..core.constants import WEBENGINE_PROFILE_DIR
from ..core.logging_setup import log
from .widgets.resource_bar import ResourceBar
from .widgets.studio_motion import BrowserLoadingScreen


class RestrictedWebPage(QWebEnginePage):
    """
    - Переход по ссылке на другой хост/порт (документация, GitHub и т.п.)
      отменяется и открывается в системном браузере.
    - Любая попытка открыть "новое окно" (window.open, target=_blank,
      Ctrl+клик) не создаёт нового окна: если итоговый адрес — тот же
      ComfyUI, страница просто переходит на него в этом же окне; если
      сторонний домен — уходит в системный браузер.
    """

    def __init__(self, profile, allowed_host, allowed_port, parent=None):
        super().__init__(profile, parent)
        self._allowed_host = allowed_host
        self._allowed_port = allowed_port

    def _is_external(self, url: QUrl) -> bool:
        return not (
            url.host() == self._allowed_host and url.port(80) == self._allowed_port
        )

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if is_main_frame and self._is_external(url):
            QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    def createWindow(self, _window_type):
        temp_page = QWebEnginePage(self.profile(), self)

        def handle(url):
            if self._is_external(url):
                QDesktopServices.openUrl(url)
            else:
                self.setUrl(url)
            temp_page.deleteLater()

        temp_page.urlChanged.connect(handle)
        return temp_page


class SharedBrowserProfile(QObject):
    """One persistent profile and one download handler for the ComfyUI family."""

    def __init__(self, name, directory, parent=None):
        super().__init__(parent)
        os.makedirs(directory, exist_ok=True)
        self.profile = QWebEngineProfile(name, self)
        self.profile.setPersistentStoragePath(directory)
        self._views = {}
        self.profile.downloadRequested.connect(self._download)

    def attach(self, engine_page, browser):
        self._views[engine_page] = browser

    def detach(self, engine_page):
        self._views.pop(engine_page, None)

    def _download(self, request):
        browser = self._views.get(request.page())
        if browser is None:
            request.cancel()
        else:
            browser._on_download_requested(request)


class BrowserPage(QWidget):
    # Имя/папка профиля WebEngine и подписи кнопок -- атрибуты класса, чтобы
    # другой сервис (Ultimate RVC, см. rvc_browser_page.py) мог показать
    # свой веб-интерфейс в такой же странице со СВОИМ профилем: два
    # QWebEngineProfile с одним именем и одной папкой хранилища мешали бы
    # друг другу. Каждый сервис использует собственный профиль.
    PROFILE_NAME = "comfyui_launcher"
    PROFILE_DIR = WEBENGINE_PROFILE_DIR
    BACK_TEXT = "← В лаунчер"
    STOP_TEXT = "Остановить ComfyUI"
    SETTINGS_TOOLTIP = "Вернуться в лаунчер. ComfyUI продолжит работу."
    STOP_TOOLTIP = "Остановить процесс ComfyUI"
    LEGACY_RESOURCES = True
    DOWNLOADS_ENABLED = False
    LOAD_ERROR_TEXT = "Не удалось загрузить интерфейс. Повторите загрузку страницы."

    settings_requested = Signal()
    stop_requested = Signal()
    load_finished = Signal(bool)
    engine_page_created = Signal(object)

    def __init__(self, loc=None, parent=None, *, shared_profile=None):
        super().__init__(parent)
        self.loc = loc
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        top_bar = QWidget()
        top_bar.setFixedHeight(40)
        # Общий QSS задаёт цвет панели в соответствии с темой приложения.
        self._top_row = QHBoxLayout(top_bar)
        self._top_row.setContentsMargins(10, 0, 10, 0)

        self.address_label = QLabel("")
        self._top_row.addWidget(self.address_label)

        self.resource_bar = ResourceBar(loc=self.loc)
        self._top_row.addWidget(self.resource_bar)
        self.resource_bar.setVisible(self.LEGACY_RESOURCES)
        self._modern_interface = False

        self._top_row.addStretch(1)

        self.settings_btn = QPushButton(self._tr(self.BACK_TEXT))
        self.settings_btn.setToolTip(self._tr(self.SETTINGS_TOOLTIP))
        self.settings_btn.setFlat(True)
        self.settings_btn.clicked.connect(self.settings_requested.emit)
        self._top_row.addWidget(self.settings_btn)

        self.stop_btn = QPushButton(self._tr(self.STOP_TEXT))
        self.stop_btn.setToolTip(self._tr(self.STOP_TOOLTIP))
        self.stop_btn.setFlat(True)
        self.stop_btn.clicked.connect(self.stop_requested.emit)
        self._top_row.addWidget(self.stop_btn)

        layout.addWidget(top_bar)

        self.view = QWebEngineView()
        self.view.setContextMenuPolicy(Qt.NoContextMenu)
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.view.renderProcessTerminated.connect(self._renderer_stopped)
        self._browser_stack = QStackedWidget()
        self._loading_label = QLabel(self._tr("Загрузка интерфейса..."))
        self._loading_label.setAlignment(Qt.AlignCenter)
        self._loading_label.setWordWrap(True)
        self._browser_stack.addWidget(self._loading_label)
        self._loading_screen = BrowserLoadingScreen()
        self._loading_screen.set_caption(self._tr("Загрузка…"))
        self._browser_stack.addWidget(self._loading_screen)
        self._browser_stack.addWidget(self.view)
        layout.addWidget(self._browser_stack)

        self._retry_btn = QPushButton(self._tr("Повторить загрузку"))
        self._retry_btn.clicked.connect(self._retry)
        layout.addWidget(self._retry_btn, alignment=Qt.AlignHCenter)
        self._retry_btn.hide()

        self._shared_profile = shared_profile
        self._profile = shared_profile.profile if shared_profile is not None else None
        self._page = None
        self._profile_ready = True
        self._port = None
        self._pending_port = None
        self._allow_downloads = False
        self._loading = False
        self._load_failed = False
        # True только когда встроенная страница ComfyUI реально
        # догрузилась — до этого runJavaScript() либо ничего не найдёт
        # (window.app ещё не создан фронтендом), либо выполнится в
        # контексте предыдущей/пустой страницы.
        self._page_ready = False
        self._pending_job = None
        self._ready_scripts = []

    def _tr(self, text):
        return self.loc.tr(text) if self.loc is not None else text

    def retranslate_ui(self):
        self.settings_btn.setText(self._tr(self.BACK_TEXT))
        self.settings_btn.setToolTip(self._tr(self.SETTINGS_TOOLTIP))
        self.stop_btn.setText(self._tr(self.STOP_TEXT))
        self.stop_btn.setToolTip(self._tr(self.STOP_TOOLTIP))
        self.resource_bar.retranslate_ui()
        self._update_loading_text()
        self._loading_screen.set_caption(self._tr("Загрузка…"))
        self._retry_btn.setText(self._tr("Повторить загрузку"))

    def load(self, port, *, allow_downloads=False):
        self._port = port
        self._pending_port = port
        self._allow_downloads = allow_downloads or self.DOWNLOADS_ENABLED
        self._loading = True
        self._page_ready = False
        self._load_failed = False
        self._retry_btn.hide()
        self._update_loading_text()
        self._show_loading_screen()
        self.address_label.setText(f"http://127.0.0.1:{port}/")
        if self._profile is None:
            os.makedirs(self.PROFILE_DIR, exist_ok=True)
            self._profile = QWebEngineProfile(self.PROFILE_NAME, self.view)
            self._profile.setPersistentStoragePath(self.PROFILE_DIR)
            self._on_profile_created(self._profile)

        self._load_pending_page()

    def _load_pending_page(self):
        # Очистка профиля асинхронная: навигация до её завершения может
        # зависнуть. unload() отменяет запрос, даже если профиль ещё готовится.
        if not self._profile_ready or self._pending_port is None:
            return
        port = self._pending_port
        self._pending_port = None
        previous_page = self._page
        self._page = RestrictedWebPage(self._profile, "127.0.0.1", port, self.view)
        self._page.setBackgroundColor(self.palette().color(QPalette.Window))
        self._page.loadFinished.connect(
            lambda ok, page=self._page: self._on_page_load_finished(page, ok)
        )
        if self._shared_profile is not None:
            self._shared_profile.attach(self._page, self)
        self.engine_page_created.emit(self._page)
        self.view.setPage(self._page)
        self._delete_page(previous_page)
        self.view.load(QUrl(f"http://127.0.0.1:{port}/"))

    def _delete_page(self, page):
        if page is not None:
            if self._shared_profile is not None:
                self._shared_profile.detach(page)
            page.deleteLater()

    def _on_profile_created(self, profile):
        profile.downloadRequested.connect(self._on_download_requested)

    def _on_download_requested(self, download):
        if not self._allow_downloads:
            download.cancel()
            return
        downloads = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
        filename = download.suggestedFileName() or download.downloadFileName()
        suggested = os.path.join(downloads, filename)
        path, _filter = QFileDialog.getSaveFileName(
            self, self._tr("Сохранить файл"), suggested
        )
        if not path:
            download.cancel()
            return
        download.setDownloadDirectory(os.path.dirname(path))
        download.setDownloadFileName(os.path.basename(path))
        download.accept()
        log.info("Скачивание из встроенного браузера: %s", path)

    def _on_load_finished(self, ok):
        self._loading = False
        self._page_ready = bool(ok)
        self._load_failed = not ok
        self._update_loading_text()
        self._browser_stack.setCurrentWidget(self.view if ok else self._loading_label)
        self._retry_btn.setVisible(not ok and self._port is not None)
        self.load_finished.emit(ok)
        if ok and self._pending_job is not None:
            self.open_job(self._pending_job)
        if ok and self._page is not None:
            scripts, self._ready_scripts = self._ready_scripts, []
            for script in scripts:
                self._page.runJavaScript(script)

    def _on_page_load_finished(self, page, ok):
        if page is self._page:
            self._on_load_finished(ok)

    def _update_loading_text(self):
        text = self.LOAD_ERROR_TEXT if self._load_failed else "Загрузка интерфейса..."
        self._loading_label.setText(self._tr(text))

    def _renderer_stopped(self, _status, _exit_code):
        if self._port is not None:
            self._on_load_finished(False)

    def _retry(self):
        if self._port is not None:
            self.load(self._port, allow_downloads=self._allow_downloads)

    def needs_reload(self):
        return self._port is None or self._load_failed

    def set_workspace_visibility(self, visible):
        if self._page is not None:
            self._page.setVisible(visible)

    def open_job(self, prompt_id):
        if not self._page_ready:
            self._pending_job = prompt_id
            return
        self._pending_job = None
        self._page.runJavaScript(f"window.openStudioJob?.({json.dumps(prompt_id)})")

    def run_when_ready(self, script):
        if self._page is not None and self._page_ready:
            self._page.runJavaScript(script)
        else:
            self._ready_scripts.append(script)

    def flush_ieditor_draft(self, on_done=None):
        page = self._page
        if page is None or not self._page_ready:
            if on_done is not None:
                on_done(True)
            return
        if on_done is None:
            page.runJavaScript("void window.flushIEditorDraft?.()")
            return

        # Qt WebEngine's JavaScript callback cannot return a Promise. Leave
        # the page alive until its own save resolves so its request can finish.
        page.runJavaScript("""
            window.studioDraftCloseResult = '';
            Promise.resolve(window.flushIEditorDraft?.()).then(
                saved => { window.studioDraftCloseResult = saved === false ? 'failed' : 'saved'; },
                () => { window.studioDraftCloseResult = 'failed'; }
            );
        """)

        def check(remaining):
            if page is not self._page or not self._page_ready:
                on_done(False)
                return

            def receive(value):
                if value or remaining == 0:
                    on_done(value == "saved")
                else:
                    QTimer.singleShot(100, self, lambda: check(remaining - 1))

            page.runJavaScript("window.studioDraftCloseResult", receive)

        check(50)

    def _show_loading_screen(self):
        screen = self._loading_screen if self._modern_interface else self._loading_label
        self._browser_stack.setCurrentWidget(screen)

    def apply_color_palette(self, palette_id):
        """Переключает встроенную палитру ComfyUI в УЖЕ открытой странице —
        через тот же JS-вызов, который выполняется, когда пользователь сам
        меняет тему в диалоге настроек ComfyUI. Это применяет палитру
        мгновенно и параллельно сохраняет её на бэкенде — перезапуск
        сервера не нужен, в отличие от правки comfy.settings.json на диске.

        Пробуем новый API фронтенда (app.extensionManager.setting.set),
        и, если его нет в этой сборке фронтенда, откатываемся на legacy
        (app.ui.settings.setSettingValue) — оба существуют для обратной
        совместимости в разных версиях ComfyUI_frontend.
        """
        if self._page is None or not self._page_ready:
            return

        js = f"""
        (function() {{
            try {{
                var value = {json.dumps(palette_id)};
                if (window.app && window.app.extensionManager
                        && window.app.extensionManager.setting) {{
                    window.app.extensionManager.setting.set('Comfy.ColorPalette', value);
                }} else if (window.app && window.app.ui && window.app.ui.settings) {{
                    window.app.ui.settings.setSettingValue('Comfy.ColorPalette', value);
                }}
            }} catch (e) {{
                console.error('ComfyUIStudio: не удалось применить палитру', e);
            }}
        }})();
        """
        self._page.runJavaScript(js)

    def update_stats(self, stats: dict):
        self.resource_bar.update_stats(stats)

    def configure_appearance(self, config):
        mode = interface_mode(config.get("studio_interface"))
        modern = mode != LEGACY
        if modern != self._modern_interface:
            self._modern_interface = modern
            if modern:
                self._top_row.removeWidget(self.resource_bar)
                self.layout().insertWidget(1, self.resource_bar)
            else:
                self.layout().removeWidget(self.resource_bar)
                self._top_row.insertWidget(1, self.resource_bar)
            self.resource_bar.setVisible(modern or self.LEGACY_RESOURCES)
        motion = config.get("studio_motion", True)
        self.resource_bar.configure(mode, motion)
        if modern:
            self._loading_screen.configure(mode, motion)
        if self._loading:
            self._show_loading_screen()

    def unload(self):
        # Отвязываем страницу от вида перед уничтожением процесса,
        # чтобы не тянуть загрузку "мёртвого" сервера.
        self._page_ready = False
        self._loading = False
        self._load_failed = False
        self._port = None
        self._pending_port = None
        self._pending_job = None
        self._ready_scripts.clear()
        self._allow_downloads = False
        self._retry_btn.hide()
        self._update_loading_text()
        self._browser_stack.setCurrentWidget(self._loading_label)
        page, self._page = self._page, None
        if page is not None:
            self.view.setPage(None)
            self._delete_page(page)

