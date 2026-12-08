"""
Главное окно лаунчера и точка входа при самостоятельном запуске.

Вынесено из comfyui_launcher.py (этап 1 дорожной карты).
"""

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from subprocess import SubprocessError

import psutil
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMessageBox,
    QSystemTrayIcon,
)

from comfyui_studio.i18n import LocalizationManager
from comfyui_studio.themes.theme_manager import ThemeManager

from ..core.background import BackgroundTask
from ..core.comfy_api import ComfyAPIClient, QueueState
from ..core.comfy_process import ProcessLogBridge
from ..core.config import take_load_warning
from ..core.config_store import ConfigStore
from ..core.constants import APP_NAME, PROJECT_ROOT
from ..core.launch_mode import (
    COMFYUI,
    LM_STUDIO,
    LM_STUDIO_APP,
    RVC,
    RVC_GRADIO,
    is_comfy_family,
    mode_label,
    normalize_mode,
    rvc_process_kind,
)
from ..core.logging_setup import ICON_PATH, log, set_console_log_level
from ..core.managed_process import terminate_process_tree
from ..core.rvc_process import MODE_APP, MODE_GRADIO, rvc_settings
from ..core.system_monitor import ResourceMonitor
from ..core.workloads import (
    WorkloadIdentity,
    active_port,
    active_workloads,
    owned_workloads,
    stop_workload,
)
from ..integration.comfy_theme import COMFY_PALETTE_MAP
from .browser_page import BrowserPage, SharedBrowserProfile
from .launch_controller import LaunchController
from .lm_studio_app_controller import LmStudioAppController
from .lm_studio_browser_page import LmStudioBrowserPage
from .lm_studio_controller import LmStudioController
from .lm_studio_page import LmStudioPage
from .queue_controller import QueueController
from .remote_controller import RemoteController
from .result_transfer_controller import ResultTransferController
from .rvc_browser_page import RvcBrowserPage
from .rvc_controller import FAILED as RVC_FAILED
from .rvc_controller import RUNNING as RVC_RUNNING
from .rvc_controller import STARTING as RVC_STARTING
from .rvc_controller import STOPPED as RVC_STOPPED
from .rvc_controller import RvcController
from .settings_page import SettingsPage
from .tray import TrayIcon
from .workspace import Workspace


@dataclass
class ShutdownPlan:
    desktop_modes: list[str]
    remote_workloads: dict[str, WorkloadIdentity]
    lm_studio: bool
    lm_studio_app: bool
    remote: bool
    rvc: bool
    attached_comfy: bool
    queue_port: int | None
    queue: QueueState | None = None
    queue_error: Exception | None = None


def _stop_for_shutdown(stop, label):
    try:
        return stop() is not False
    except (OSError, RuntimeError, SubprocessError, ValueError, psutil.Error):
        log.exception("Failed to stop %s", label)
        return False


class MainWindow(QMainWindow):
    workspace_page_created = Signal(str, object)

    def __init__(self, theme_manager: ThemeManager, loc=None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1400, 900)
        if os.path.isfile(ICON_PATH):
            self.setWindowIcon(QIcon(ICON_PATH))

        self.theme_manager = theme_manager
        self.loc = loc
        # Единственный источник правды по конфигурации (R7): им же
        # пользуются страница настроек, диалог и контроллеры.
        self.config = ConfigStore()
        # применяем сохранённый уровень консольного логирования как можно
        # раньше -- см. ui/settings/advanced_page.py и
        # core/logging_setup.set_console_log_level (этап 4 дорожной карты)
        set_console_log_level(self.config.get("log_level", "INFO"))
        self._quitting = False
        self._stop_queue_task = BackgroundTask(self)
        self._stop_confirmation_pending = False
        self._stop_draft_pending = False
        self._shutdown_task = BackgroundTask(self)
        self._shutdown_pending = False
        self._shutdown_remote_workloads: dict[str, WorkloadIdentity] = {}

        self.log_bridge = ProcessLogBridge()
        self.log_bridge.line_received.connect(self._on_process_log_line)

        self.settings_page = SettingsPage(self.config, theme_manager, loc)
        self._comfy_profile = None
        self._workspace_ready: dict[str, Callable[[BrowserPage], None]] = {}
        self.workspace = Workspace(self.settings_page, self._create_workspace_page, loc, self)
        self.stack = self.workspace.stack
        self.setCentralWidget(self.workspace)
        self.workspace.launcher_requested.connect(self._show_settings_keep_running)
        self.workspace.stop_comfy_requested.connect(self._stop_and_show_settings)

        self.settings_page.stop_requested.connect(self._stop_and_show_settings)
        self.settings_page.quit_studio_requested.connect(self.quit_studio)
        self.settings_page.restart_studio_requested.connect(self.restart_studio)

        # Remote (R4): процесс, опрос готовности и вызовы его локального
        # API живут в RemoteController (ui/remote_controller.py). Remote
        # независим от ComfyUI/Imagine (см. §0.1 дорожной карты Remote).
        self.remote = RemoteController(self.settings_page, parent=self, config=self.config)
        self.remote.log_line.connect(self.log_bridge.line_received)
        self.settings_page.remote_enable_toggled.connect(self.remote.on_enable_toggled)
        self.settings_page.remote_pairing_requested.connect(self.remote.request_pairing)
        self.settings_page.remote_ssh_setup_requested.connect(self.remote.request_ssh_setup)
        self.settings_page.remote_refresh_devices_requested.connect(self.remote.refresh_devices)
        self.settings_page.remote_revoke_requested.connect(self.remote.revoke)

        # Цепочка запуска ComfyUI -> Imagine (R5): процессы, watcher'ы,
        # откат и отмена живут в LaunchController (ui/launch_controller.py).
        # За окном — только переключение страниц, браузер и тема.
        self.launch_controller = LaunchController(
            self.settings_page,
            self.log_bridge,
            self.theme_manager.current_theme,
            loc=self.loc,
            parent=self,
        )
        self.launch_controller.comfy_ready.connect(self._show_comfyui_browser)
        self.launch_controller.web_app_ready.connect(self._show_web_app_browser)
        self.settings_page.launch_requested.connect(self._on_launch)
        self.settings_page.web_app_open_requested.connect(self._open_running_web_app)
        self.settings_page.cancel_requested.connect(self._on_cancel_launch)

        # Ultimate RVC: процесс и watcher -- в RvcController.
        self.rvc = RvcController(self.config, loc=self.loc, parent=self)
        self._rvc_show_on_ready = False
        # Запуск/остановка RVC -- только с главного экрана (список режимов +
        # полоса «запущен»); в настройках остались только параметры.
        self.rvc.notice.connect(self.settings_page.set_status)
        self.rvc.state_changed.connect(self._on_rvc_state_changed)
        self.rvc.ready.connect(self._on_rvc_ready)
        # Главный экран: «Запустить» в режимах Ultimate RVC, полоса «запущен»
        # и вывод процесса в общую панель лога (как у ComfyUI).
        self.settings_page.rvc_launch_requested.connect(self._on_main_rvc_launch)
        self.settings_page.rvc_open_requested.connect(self._show_rvc_browser)
        self.settings_page.rvc_stop_requested.connect(self._stop_rvc_and_show_settings)
        self.rvc.log_line.connect(self.settings_page.log_panel.append_line)

        self.lm_studio = LmStudioController(self.config, loc=self.loc, parent=self)
        self.lm_studio.state_changed.connect(self._on_lm_studio_state_changed)
        self.lm_studio.ready.connect(self._show_lm_studio)
        self.lm_studio.releasing.connect(lambda: self.workspace.drop(LM_STUDIO))
        self.settings_page.lm_studio_launch_requested.connect(self._start_lm_studio_original)
        self.settings_page.lm_studio_open_requested.connect(self._open_lm_studio)
        self.settings_page.lm_studio_stop_requested.connect(self._stop_lm_studio)

        self.lm_studio_app = LmStudioAppController(self.config, loc=self.loc, parent=self)
        self.lm_studio_app.state_changed.connect(self._on_lm_studio_app_state_changed)
        self.lm_studio_app.ready.connect(self._show_lm_studio_app)
        self.lm_studio_app.releasing.connect(lambda: self.workspace.drop(LM_STUDIO_APP))
        self.settings_page.lm_studio_app_launch_requested.connect(self._start_lm_studio_app)

        self.theme_manager.theme_applied.connect(self._on_app_theme_applied)

        self.stack.setCurrentWidget(self.settings_page)

        tray_icon = QIcon(ICON_PATH) if os.path.isfile(ICON_PATH) else self.windowIcon()
        self.tray = TrayIcon(tray_icon, loc)
        self.tray.show_window_requested.connect(self._restore_from_tray)
        self.tray.stop_requested.connect(self._stop_and_show_settings)
        self.tray.quit_requested.connect(self._quit_from_tray)
        self.tray.show()

        if self.loc is not None:
            self.loc.language_changed_externally.connect(self._retranslate_secondary_ui)
        self.settings_page.language_changed.connect(self._retranslate_secondary_ui)

        # Трей должен существовать до первого срабатывания монитора —
        # start() сразу делает один опрос, а не ждёт первый тик таймера.
        self.resource_monitor = ResourceMonitor(
            self._get_running_port, discover_port=self.remote.monitored_comfy_port
        )
        self.queue = QueueController(self, self.open_workspace_job)
        self.result_transfer = ResultTransferController(self)
        self.workspace.queue_requested.connect(self.queue.show)
        self.resource_monitor.stats_updated.connect(self._on_stats_updated)
        self.log_bridge.progress_chunk_received.connect(
            self.resource_monitor.feed_log_line
        )
        self.resource_monitor.start()

        # НОВОЕ (Remote, этап 1): поднимаем Remote сразу при старте
        # лаунчера, если он был включён в прошлый раз -- НЕ дожидаясь
        # запуска ComfyUI (в отличие от Imagine, который стартует только
        # вслед за готовым ComfyUI-сервером, см. LaunchController.on_server_ready();
        # у Remote нет такой зависимости, см. §0.1 дорожной карты).
        if self.config.get("remote", {}).get("enabled"):
            self.remote.start()

        # Автозапуск Ultimate RVC -- после показа окна (singleShot), и без
        # перехода на его страницу: автозапуск не должен перехватывать вид.
        if rvc_settings(self.config.cfg)["auto_start"]:
            QTimer.singleShot(0, self._autostart_rvc)

    # -- лог процесса ComfyUI -----------------------------------------

    def _on_process_log_line(self, line):
        self.settings_page.log_panel.append_line(line)

    # -- мониторинг ------------------------------------------------------

    def _get_running_port(self):
        return self.launch_controller.running_port()

    def _on_stats_updated(self, stats):
        self.tray.update_stats(stats)
        self.settings_page.resource_bar.update_stats(stats)
        self.settings_page.dashboard.update_stats(stats)
        self.remote.publish_pc_status(stats)
        if not self._shutdown_pending:
            self._refresh_workspace_processes(stats)

    def _refresh_workspace_processes(self, stats=None):
        workloads = active_workloads()
        comfy_running = self.launch_controller.is_comfy_running()
        desktop_modes = self.launch_controller.stop_targets()
        self.workspace.set_comfy_running(COMFYUI in workloads or comfy_running)
        for mode in self.workspace.modes():
            page = self.workspace.page(mode)
            if stats is not None and isinstance(page, BrowserPage):
                page.update_stats(stats)
            if not is_comfy_family(mode):
                continue
            instance = workloads.get(mode)
            if instance is not None and instance[2] is not None:
                self.workspace.refresh(mode, instance[2], instance)
            elif self.workspace.instance_id(mode) is not None and mode not in desktop_modes and not (
                mode == COMFYUI and comfy_running
            ):
                self.workspace.drop(mode)

    # -- запуск/остановка ------------------------------------------------

    def _session_cfg(self):
        """Конфиг ТЕКУЩЕЙ сессии ComfyUI — снимок на момент нажатия
        «Запустить» (порт, на котором он реально поднят, флаг синхронизации
        темы). Изменения в настройках после запуска сюда не попадают, как и
        раньше; до первого запуска — актуальный конфиг из хранилища."""
        return self.launch_controller.cfg or self.config.cfg

    def _on_launch(self, cfg):
        self.launch_controller.launch(cfg)

    def _open_running_web_app(self, mode, port, comfy_port):
        if mode == LM_STUDIO_APP:
            self.lm_studio_app.open_running(port)
        else:
            self.launch_controller.open_running_app(mode, port, comfy_port, self.config.cfg)

    def _create_workspace_page(self, mode):
        if mode == LM_STUDIO:
            page = LmStudioPage(self.loc)
            page.stop_requested.connect(self._stop_lm_studio)
        elif mode == LM_STUDIO_APP:
            page = LmStudioBrowserPage(self.loc)
            page.stop_requested.connect(self._stop_lm_studio)
        elif mode in (RVC, RVC_GRADIO):
            page = RvcBrowserPage(self.loc)
            page.stop_requested.connect(self._stop_rvc_and_show_settings)
        else:
            if self._comfy_profile is None:
                self._comfy_profile = SharedBrowserProfile(BrowserPage.PROFILE_NAME, BrowserPage.PROFILE_DIR, self)
            page = BrowserPage(self.loc, shared_profile=self._comfy_profile)
            page.stop_btn.hide()
            if mode == COMFYUI:
                page.load_finished.connect(self._sync_comfy_theme_after_load)
        page.settings_btn.hide()
        if isinstance(page, BrowserPage):
            page.configure_appearance(self.config.cfg)
            self.config.changed.connect(page.configure_appearance)
        self.workspace_page_created.emit(mode, page)
        return page

    def _show_comfyui_browser(self):
        log.info("Открываю встроенный браузер на ComfyUI")
        self.settings_page.hide_launch_progress()
        self._show_web_app_browser(COMFYUI, self._session_cfg()["port"])

    def _show_web_app_browser(self, mode, port):
        page = self.workspace.open(mode, port, active_workloads().get(mode))
        ready = self._workspace_ready.pop(mode, None)
        if ready is not None:
            ready(page)

    def open_workspace_job(self, mode, prompt_id, comfy_port):
        return self.open_workspace_tool(mode, lambda page: page.open_job(prompt_id), comfy_port=comfy_port)

    def open_workspace_tool(self, mode, ready, *, comfy_port=None):
        if not is_comfy_family(mode) or self._shutdown_pending:
            return False
        workloads = active_workloads()
        active_comfy = workloads.get(COMFYUI)
        running_port = self._get_running_port() or (active_comfy[2] if active_comfy else None)
        comfy_port = comfy_port or running_port
        if comfy_port is None:
            return False
        instance = workloads.get(mode)
        port = comfy_port if mode == COMFYUI else instance[2] if instance else None
        if port is not None:
            self._workspace_ready[mode] = ready
            self._open_running_web_app(mode, port, comfy_port)
            self._restore_from_tray()
            return True
        if comfy_port == running_port:
            self._workspace_ready[mode] = ready
            self._on_launch(dict(self.config.cfg, interface=mode, port=comfy_port))
            return True
        return False

    def _sync_comfy_theme_after_load(self, ok):
        if ok:
            self._on_app_theme_applied(self.theme_manager.current_theme())

    def _on_app_theme_applied(self, theme_name):
        """Живая, без перезапуска, синхронизация палитры ComfyUI при смене
        темы приложения — см. apply_color_palette() в BrowserPage."""
        page = self.workspace.page(COMFYUI)
        if page is None or not self._session_cfg().get("sync_comfy_theme"):
            return
        if not self.launch_controller.is_comfy_running():
            return
        palette = COMFY_PALETTE_MAP.get(theme_name, "dark")
        page.apply_color_palette(palette)

    def _show_settings_keep_running(self):
        running = self.launch_controller.is_comfy_running()
        self.settings_page.set_server_running(running, self._session_cfg().get("port"))
        self.workspace.show_launcher()

    def _stop_and_show_settings(self):
        self._check_comfy_queue(self._confirm_stop_and_show_settings)

    def _check_comfy_queue(self, on_done):
        if self._quitting or self._stop_confirmation_pending or self._stop_draft_pending or self._shutdown_pending:
            return
        self._stop_confirmation_pending = True

        def finish(queue, error):
            try:
                on_done(queue, error)
            finally:
                self._stop_confirmation_pending = False

        self._stop_queue_task.run(
            lambda: ComfyAPIClient().get_queue(port=self._get_running_port() or active_port(COMFYUI)),
            finish,
        )

    def _confirm_comfy_action(self, action, message, queue, error, *, check_queue=True, details=""):
        tr = self.settings_page._tr
        title = tr(action)
        message = tr(message) + details
        if check_queue and (queue is None or error is not None):
            message += "\n\n" + tr("Не удалось получить состояние очереди ComfyUI.")
        elif check_queue and (queue.running or queue.pending):
            message += "\n\n" + tr(
                "Выполняемые задания — {}. Ожидающие задания — {}. "
                "Остановка прервёт выполнение и очистит очередь."
            ).format(queue.running, queue.pending)

        dialog = QMessageBox(QMessageBox.Warning, title, message, parent=self)
        accept = dialog.addButton(title, QMessageBox.AcceptRole)
        cancel = dialog.addButton(tr("Отмена"), QMessageBox.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        confirmed = dialog.clickedButton() is accept
        dialog.deleteLater()
        return confirmed

    def _confirm_stop_and_show_settings(self, queue, error):
        if self._confirm_comfy_action(
            "Остановить ComfyUI", "Остановить общий сервер ComfyUI и зависимые приложения?", queue, error,
        ):
            def stop(saved):
                self._stop_draft_pending = False
                if not saved:
                    self.workspace.warn_draft_unsaved()
                    return
                self.launch_controller.stop()
                self._refresh_workspace_processes()
                self.workspace.show_launcher()

            self._stop_draft_pending = True
            self.workspace.flush_ieditor_draft(stop)

    # -- LM Studio ---------------------------------------------------------

    def _on_lm_studio_state_changed(self, state, message):
        self.settings_page.set_lm_studio_state(state, message)
        self.settings_page.settings_dialog.lm_studio_page.set_state(state)
        if state in ("stopped", "failed", "failed_active"):
            self.workspace.drop(LM_STUDIO)

    def _show_lm_studio(self, hwnd):
        try:
            self.workspace.open(LM_STUDIO, hwnd, hwnd)
        except (RuntimeError, OSError) as error:
            self.workspace.drop(LM_STUDIO)
            self.lm_studio.fail(
                self.loc.tr("Не удалось открыть окно LM Studio: {}").format(error)
                if self.loc is not None else f"Не удалось открыть окно LM Studio: {error}"
            )
            return
        self.showNormal()
        self.raise_()

    def _stop_lm_studio(self):
        if self.lm_studio_app.state in ("starting", "running", "failed_active"):
            self.lm_studio_app.stop()
        else:
            self.lm_studio.stop()

    def _start_lm_studio_original(self):
        if self.lm_studio_app.state in ("starting", "running", "failed_active"):
            return
        self.lm_studio.start()

    def _start_lm_studio_app(self):
        if self.lm_studio.state in ("starting", "running", "failed_active"):
            return
        self.lm_studio_app.start()

    def _open_lm_studio(self):
        if self.lm_studio_app.state == "running":
            self._show_lm_studio_app(self.lm_studio_app.port)
        elif self.lm_studio_app.state == "failed_active":
            self.lm_studio_app.start()
        else:
            self.lm_studio.start()

    def _show_lm_studio_app(self, port):
        self.workspace.open(LM_STUDIO_APP, port, active_workloads().get(LM_STUDIO_APP))

    def _on_lm_studio_app_state_changed(self, state, message):
        self.settings_page.set_lm_studio_state(state, message)
        if state == "failed_active":
            self.settings_page.lm_studio_open_btn.setEnabled(True)
        self.settings_page.settings_dialog.lm_studio_page.set_state(state)
        if state in ("stopped", "failed", "failed_active"):
            self.workspace.drop(LM_STUDIO_APP)

    # -- Ultimate RVC ------------------------------------------------------

    def _rvc_kind_for_selected_mode(self):
        """Какой RVC запускать при автозапуске: по выбранному режиму, а если
        выбран не RVC -- собственное приложение Studio."""
        mode = normalize_mode(self.config.get("interface"))
        return rvc_process_kind(mode) or MODE_APP

    def _autostart_rvc(self):
        self._rvc_show_on_ready = False
        self.rvc.start(self._rvc_kind_for_selected_mode())

    def _on_main_rvc_launch(self, mode):
        # SettingsPage уже сделал flush() диалога настроек. Журнал на
        # главном экране теперь показывает вывод RVC -- живой лог.
        self._rvc_show_on_ready = True
        self.settings_page.set_status("")
        self.rvc.start(rvc_process_kind(mode) or MODE_APP)

    def _on_cancel_launch(self):
        """«Отмена» на полосе прогресса: полоса общая для ComfyUI и RVC."""
        if self.rvc.state == RVC_STARTING:
            self._stop_rvc_and_show_settings()
        else:
            self.launch_controller.cancel()

    def _update_main_screen_for_rvc(self, state, message):
        page = self.settings_page
        if state == RVC_STARTING:
            if page.progress_row.isVisible() and page._rvc_busy:
                page.update_rvc_progress(message)
            else:
                page.show_rvc_progress(message)
            return
        page.hide_rvc_progress()
        if state == RVC_RUNNING:
            mode = RVC_GRADIO if self.rvc.kind == MODE_GRADIO else RVC
            page.set_rvc_running(True, self.rvc.port, mode)
        else:
            page.set_rvc_running(False)
            if state == RVC_FAILED:
                page.set_status(message)

    def _on_rvc_state_changed(self, state, message):
        self.settings_page.settings_dialog.rvc_page.set_state(state, message)
        self._update_main_screen_for_rvc(state, message)
        if state in (RVC_STOPPED, RVC_FAILED):
            self.workspace.drop(RVC)
            self.workspace.drop(RVC_GRADIO)

    def _on_rvc_ready(self, _port):
        if self._rvc_show_on_ready:
            self._show_rvc_browser()

    def _show_rvc_browser(self):
        port = self.rvc.port
        if port is None or self.rvc.state != RVC_RUNNING:
            return
        mode = RVC_GRADIO if self.rvc.kind == MODE_GRADIO else RVC
        self.workspace.open(mode, port, active_workloads().get(RVC))
        self._restore_from_tray()

    def _stop_rvc_and_show_settings(self):
        self.rvc.stop()

    # -- трей --------------------------------------------------------

    def _retranslate_secondary_ui(self, _code):
        """Перевыставляет тексты того, что вне SettingsPage.settings_dialog
        (у него своя обработка смены языка, см. AppSettingsDialog.
        _on_language_changed/_on_language_changed_externally): страницу
        браузера, меню трея, и сам домашний экран SettingsPage (лог,
        статус, кнопки запуска/остановки, "Другие инструменты").
        Вызывается и при локальной смене языка (комбобокс в General
        внутри AppSettingsDialog), и при внешней (см. shared_language.py
        — например, язык сменили из уже открытого окна PromptVault).

        До этой правки здесь ретранслировались только browser_page/tray
        -- SettingsPage.retranslate_ui() был определён, но не вызывался
        НИОТКУДА после переноса языка/темы в AppSettingsDialog (этап 4
        дорожной карты рефакторинга): раньше комбобокс языка жил прямо в
        SettingsPage и сам себя ретранслировал сразу же при переключении,
        и этот метод было незачем трогать -- после переноса он остался
        обрабатывать только "всё остальное", забыв про сам домашний
        экран. Из-за этого лог/статус/кнопки на домашнем экране оставались
        на прежнем языке до перезапуска приложения, хотя дерево настроек и
        окна остальных инструментов обновлялись сразу же."""
        self.workspace.retranslate_ui()
        self.queue.retranslate()
        self.tray.retranslate_ui()
        self.settings_page.retranslate_ui()

    def _restore_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_from_tray(self):
        self._request_shutdown()

    def quit_studio(self):
        """Полностью закрывает ВСЮ ComfyUI Studio (лаунчер + окна
        остальных инструментов, если открыты) -- то же самое, что пункт
        «Выход» в трее (см. _quit_from_tray выше), просто вызывается из
        единого дерева настроек (Advanced -> Application, см.
        ui/settings/advanced_page.py). Подтверждение уже было запрошено
        в AdvancedSettingsPage — сюда попадаем, только если пользователь
        согласился."""
        log.info("Завершение работы ComfyUI Studio по запросу пользователя (Настройки)")
        self._request_shutdown()

    def restart_studio(self):
        log.info("Перезапуск ComfyUI Studio по запросу пользователя (Настройки)")
        self._request_shutdown(restart=True)

    def _request_shutdown(self, *, restart=False):
        if self._quitting or self._stop_confirmation_pending or self._stop_draft_pending or self._shutdown_pending:
            return
        self._shutdown_pending = True
        self._set_shutdown_enabled(False)
        remote_pid = self.remote.shutdown_pid()
        desktop_modes = self.launch_controller.stop_targets()
        local_services = (
            self.lm_studio.is_active(), self.lm_studio_app.is_active(),
            remote_pid is not None, self.rvc.is_active(),
        )
        self._shutdown_task.run(
            lambda: self._inspect_shutdown(desktop_modes, remote_pid, local_services),
            lambda plan, error: self._confirm_shutdown(restart, plan, error),
        )

    def _inspect_shutdown(self, desktop_modes, remote_pid, local_services):
        remote_workloads = owned_workloads(remote_pid, self._shutdown_remote_workloads)
        port = self._get_running_port() or active_port(COMFYUI)
        stop_comfy = COMFYUI in desktop_modes or COMFYUI in remote_workloads
        plan = ShutdownPlan(
            desktop_modes, remote_workloads, *local_services,
            attached_comfy=bool(port and not stop_comfy), queue_port=port if stop_comfy else None,
        )
        if plan.queue_port is not None:
            try:
                plan.queue = ComfyAPIClient().get_queue(port=plan.queue_port)
            except (OSError, ValueError, TypeError) as error:
                plan.queue_error = error
        return plan

    def _set_shutdown_enabled(self, enabled):
        self.workspace.setEnabled(enabled)
        self.settings_page.settings_dialog.setEnabled(enabled)

    def _confirm_shutdown(self, restart, plan, error):
        if error is not None:
            log.error("Failed to inspect Studio processes before shutdown", exc_info=error)
            self._show_shutdown_failure([])
            return
        tr = self.settings_page._tr
        processes = [mode_label(mode) for mode in plan.desktop_modes]
        processes.extend(tr("{} (запущен через Remote)").format(mode_label(mode)) for mode in plan.remote_workloads)
        processes.extend(label for active, label in (
            (plan.lm_studio, "LM Studio"), (plan.lm_studio_app, "LM Studio · Studio"),
            (plan.remote, "Remote"), (plan.rvc, "Ultimate RVC"),
        ) if active)
        details = "\n\n" + tr("Будут остановлены {}.").format(", ".join(processes)) if processes else ""
        if plan.attached_comfy:
            details += "\n\n" + tr("Подключённый сервер ComfyUI продолжит работу.")
        action = "Перезапустить Studio" if restart else "Выйти из Studio"
        if details and not self._confirm_comfy_action(
            action, action + "?", plan.queue, plan.queue_error,
            check_queue=plan.queue_port is not None, details=details,
        ):
            self._shutdown_pending = False
            self._set_shutdown_enabled(True)
            return

        self.workspace.flush_ieditor_draft(lambda saved: self._begin_shutdown(restart, plan, saved))

    def _begin_shutdown(self, restart, plan, saved):
        if not saved:
            self._shutdown_pending = False
            self._set_shutdown_enabled(True)
            self.workspace.warn_draft_unsaved()
            return
        if plan.lm_studio:
            self.lm_studio.prepare_stop()
        self.lm_studio_app.prepare_stop()
        self._shutdown_task.run(
            lambda: (not plan.lm_studio or _stop_for_shutdown(self.lm_studio.stop_process, "LM Studio"),
                     not plan.lm_studio_app or _stop_for_shutdown(self.lm_studio_app.stop_process, "LM Studio · Studio")),
            lambda results, error: self._after_lm_studio_shutdown(restart, plan, results, error),
        )

    def _after_lm_studio_shutdown(self, restart, plan, results, error):
        native, app = results if error is None else (False, False)
        if plan.lm_studio:
            self.lm_studio.finish_stop(native)
        if plan.lm_studio_app:
            self.lm_studio_app.finish_stop(app)
        remaining = [label for complete, label in ((native, "LM Studio"), (app, "LM Studio · Studio")) if not complete]
        if remaining:
            self._show_shutdown_failure(remaining)
            return

        self._shutdown_remote_workloads = plan.remote_workloads
        self.launch_controller.prepare_process_stop()
        self.remote.prepare_stop()
        self.rvc.prepare_stop()
        self._shutdown_task.run(
            lambda: self._stop_owned_services(plan),
            lambda results, error: self._finish_shutdown(restart, plan, results, error),
        )

    def _stop_owned_services(self, plan):
        desktop = _stop_for_shutdown(
            lambda: self.launch_controller.stop_processes(watchers_stopped=True), "ComfyUI",
        )
        remote = _stop_for_shutdown(self.remote.stop_process, "Remote")
        remote_workloads = {
            mode: identity for mode, identity in plan.remote_workloads.items()
            if not _stop_for_shutdown(
                lambda: stop_workload(mode, terminate_process_tree, expected=identity), mode_label(mode),
            )
        }
        rvc = _stop_for_shutdown(self.rvc.stop_process, "Ultimate RVC")
        return desktop, remote, remote_workloads, rvc

    def _finish_shutdown(self, restart, plan, results, error):
        desktop, remote, remote_workloads, rvc = results if error is None else (
            False, False, plan.remote_workloads, False,
        )
        self._shutdown_remote_workloads = remote_workloads
        self.remote.finish_stop(remote)
        self.rvc.finish_stop(rvc)
        remaining_desktop_modes = self.launch_controller.stop_targets()
        remaining = [mode_label(mode) for mode in remaining_desktop_modes]
        remaining.extend(mode_label(mode) for mode in remote_workloads)
        if not desktop and not remaining_desktop_modes:
            remaining.append("ComfyUI")
        if not remote:
            remaining.append("Remote")
        if not rvc:
            remaining.append("Ultimate RVC")
        if remaining:
            port = self._get_running_port()
            self.settings_page.hide_launch_progress()
            self.settings_page.set_server_running(port is not None, port)
            stopped_modes = (set(plan.desktop_modes) | set(plan.remote_workloads)) - (
                set(remaining_desktop_modes) | set(remote_workloads)
            )
            for mode in stopped_modes:
                self.workspace.drop(mode)
            self._show_shutdown_failure(remaining)
            return

        self._quitting = True
        if not self.close():
            self._quitting = False
            self._shutdown_pending = False
            self._set_shutdown_enabled(True)
            return
        # Give QtWebEngine time to delete pages and flush persistent storage.
        finish = self._relaunch_process if restart else QApplication.instance().quit
        QTimer.singleShot(400, finish)

    def _show_shutdown_failure(self, remaining):
        self._set_shutdown_enabled(True)
        self.showNormal()
        tr = self.settings_page._tr
        title = tr("Не удалось завершить работу Studio")
        message = (
            tr("Остались запущенные процессы — {}.").format(", ".join(remaining))
            if remaining else tr("Не удалось определить, какие процессы Studio запущены.")
        )
        dialog = QMessageBox(QMessageBox.Warning, title, message, parent=self)
        retry = dialog.addButton(tr("Повторить"), QMessageBox.AcceptRole)
        resume = dialog.addButton(tr("Вернуться в лаунчер"), QMessageBox.RejectRole)
        dialog.setDefaultButton(resume)
        dialog.setEscapeButton(resume)
        dialog.exec()
        again = dialog.clickedButton() is retry
        dialog.deleteLater()
        self._shutdown_pending = False
        if again:
            self._request_shutdown()
        else:
            self.workspace.show_launcher()

    def closeEvent(self, event):
        if not self._quitting:
            # По умолчанию сворачиваем в трей, а не завершаем работу —
            # ComfyUI (если запущен) продолжает работать в фоне.
            event.ignore()
            self.hide()
            if self.tray.supportsMessages():
                self.tray.showMessage(
                    APP_NAME,
                    "Приложение свёрнуто в трей. ComfyUI продолжает работать, "
                    "если был запущен. Чтобы выйти полностью — пункт «Выход» в трее.",
                    QSystemTrayIcon.Information,
                    4000,
                )
            return

        self.resource_monitor.stop()
        self.tray.hide()

        # Явно отвязываем страницу ComfyUI от вида перед выходом (как и
        # при возврате в настройки без остановки, см. unload() выше) --
        # иначе при резком завершении процесса QtWebEngine может не
        # успеть сбросить persistent-хранилище (IndexedDB/localStorage)
        # фронтенда ComfyUI на диск. Именно в этом сторадже фронтенд
        # держит список открытых вкладок/воркфлоу -- без сброса на диск
        # он "теряется", и после перезапуска лаунчера ComfyUI поднимается
        # с чистого листа, а сами воркфлоу приходится открывать заново.
        self.workspace.close_all()
        event.accept()

    def _relaunch_process(self):
        """Замещает текущий процесс новым запуском -- см. restart_studio()
        выше. В собранном виде (PyInstaller, sys.frozen) перезапускает
        сам .exe; при запуске из исходников -- тем же интерпретатором
        Python корневой main.py (НЕ `-m`, в отличие от того, как
        перезапускается сам по себе PromptVault -- корневой main.py это
        обычный скрипт, а не член пакета, см. PROJECT_ROOT в
        core/constants.py)."""
        python = sys.executable
        if getattr(sys, "frozen", False):
            os.execv(python, [python] + sys.argv[1:])
        else:
            main_py = os.path.join(PROJECT_ROOT, "main.py")
            os.execv(python, [python, main_py] + sys.argv[1:])




def create_window(app: QApplication) -> "MainWindow":
    """Готовит тему/язык/иконку и возвращает главное окно лаунчера, не
    запуская цикл событий -- используется как при самостоятельном запуске
    (main() ниже), так и из монолитного ComfyUIStudio (см. корневой
    main.py), где QApplication уже создан заранее и общий на все три
    инструмента комплекта."""
    if os.path.isfile(ICON_PATH):
        app.setWindowIcon(QIcon(ICON_PATH))

    if not QSystemTrayIcon.isSystemTrayAvailable():
        log.warning("Системный трей недоступен — иконка трея не будет показана")

    from comfyui_studio import shared_theme

    theme_manager = ThemeManager()
    if shared_theme.read_interface_theme() and not shared_theme.read_shared_theme():
        shared_theme.write_shared_theme(theme_manager.current_legacy_theme())
    theme_manager.apply_theme(theme_manager.current_theme(), app)

    loc = LocalizationManager()
    loc.apply_language(loc.current_language())

    log.info("=== Запуск %s ===", APP_NAME)
    window = MainWindow(theme_manager, loc)
    # config.json мог оказаться повреждён (см. core/config.py): не молчим,
    # а один раз говорим об этом пользователю, когда окно уже готово.
    warning = take_load_warning()
    if warning:
        QTimer.singleShot(0, lambda: QMessageBox.warning(window, APP_NAME, warning))
    return window



def main():
    # См. подробный комментарий у аналогичного блока в main.py (корень
    # проекта) — тот же флаг нужен и здесь, если лаунчер запускается как
    # самостоятельный процесс (напрямую этим файлом), а не через
    # монолитный main.py.
    _EXTRA_CHROMIUM_FLAGS = "--disable-features=CalculateNativeWinOcclusion"
    _existing_flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if _EXTRA_CHROMIUM_FLAGS not in _existing_flags:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
            f"{_existing_flags} {_EXTRA_CHROMIUM_FLAGS}".strip()
        )

    if hasattr(Qt, "AA_ShareOpenGLContexts"):
        QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    window = create_window(app)
    window.show()

    exit_code = app.exec()
    log.info("=== Выход, код %s ===", exit_code)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
