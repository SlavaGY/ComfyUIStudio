"""Handle result actions from the owning desktop WebEngine view."""

import json

from PySide6.QtCore import QObject, Slot
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWidgets import QMessageBox

from ...imagine.backend.comfy_client import ComfyClient
from ...result_transfer import SOURCES, ResultTransferError, save_to_promptvault, select_result
from ..core.background import BackgroundTask
from ..core.launch_mode import COMFYUI, IEDITOR
from ..core.workloads import active_port


class ResultBridge(QObject):
    def __init__(self, controller, mode, browser, engine_page, parent):
        super().__init__(parent)
        self.controller = controller
        self.mode = mode
        self.browser = browser
        self.engine_page = engine_page

    @Slot(str, int, str)
    def transfer(self, prompt_id, output_index, destination):
        self.controller.transfer(self.mode, self.browser, self.engine_page, prompt_id, output_index, destination)


class ResultTransferController:
    def __init__(self, window):
        self.window = window
        self._request = BackgroundTask(window)
        window.workspace_page_created.connect(self._connect_browser)

    def _connect_browser(self, mode, browser):
        if mode in SOURCES:
            browser.engine_page_created.connect(lambda engine: self._register_channel(mode, browser, engine))

    def _register_channel(self, mode, browser, engine_page):
        channel = QWebChannel(engine_page)
        channel.registerObject("studioResults", ResultBridge(self, mode, browser, engine_page, channel))
        engine_page.setWebChannel(channel)

    def transfer(self, source, browser, engine, prompt_id, output_index, destination):
        workspace = self.window.workspace
        url = engine.url()
        if (
            destination not in {IEDITOR, "promptvault"}
            or workspace.page(source) is not browser
            or workspace.stack.currentWidget() is not browser
            or browser.view.page() is not engine
            or url.scheme() != "http"
            or url.host() != "127.0.0.1"
            or url.port() != active_port(source)
            or self._request.is_busy()
        ):
            return
        comfy_port = self.window._get_running_port() or active_port(COMFYUI)
        if comfy_port is None:
            self._warn("Нет связи с ComfyUI.")
            return

        def verify():
            client = ComfyClient("127.0.0.1", comfy_port, timeout=5.0)
            result = select_result(client, source, prompt_id, output_index)
            if destination == "promptvault":
                return save_to_promptvault(result)
            return {
                "source": result.source,
                "prompt_id": result.prompt_id,
                "output_index": result.output_index,
            }

        def complete(result, error):
            if isinstance(error, ResultTransferError) and error.kind in {"missing", "unowned"}:
                self._warn("Результат недоступен для этого задания.")
            elif error is not None:
                self._warn("Не удалось передать изображение.")
            elif destination == "promptvault":
                if not self.window.settings_page.import_promptvault_result(result):
                    self._warn("Не удалось открыть сохранённую запись в PromptVault.")
            elif not self.window.open_workspace_tool(
                IEDITOR, lambda editor: self._offer_in_editor(editor, result), comfy_port=comfy_port,
            ):
                self._warn("Не удалось открыть IEditor.")

        self._request.run(verify, complete)

    @staticmethod
    def _offer_in_editor(editor, result):
        editor.run_when_ready(f"void window.receiveStudioResult?.({json.dumps(result)})")

    def _warn(self, message):
        tr = self.window.settings_page._tr
        QMessageBox.warning(self.window, tr("Передача изображения"), tr(message))
