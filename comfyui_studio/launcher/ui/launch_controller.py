"""Launch ComfyUI and manage the desktop app servers that share it."""

from __future__ import annotations

from subprocess import SubprocessError

import psutil
from PySide6.QtCore import QObject, Signal

from ..core.comfy_process import ComfyProcess
from ..core.config import build_extra_launch_args, prepare_launch_script
from ..core.ieditor_process import IEditorProcess, check_ieditor_port
from ..core.imagine_pony_process import ImaginePonyProcess
from ..core.imagine_process import ImagineProcess
from ..core.launch_mode import COMFYUI, IEDITOR, IMAGINE, IMAGINE_PONY
from ..core.logging_setup import log
from ..core.managed_process import terminate_process_tree
from ..core.workloads import WorkloadConflict, active_port, stop_workload
from ..integration.comfy_theme import sync_comfyui_color_palette
from .widgets.launch_watcher import ImagineLaunchWatcher, LaunchWatcher


class LaunchController(QObject):
    comfy_ready = Signal()
    web_app_ready = Signal(str, int)

    def __init__(
        self,
        view,
        log_bridge,
        current_theme,
        loc=None,
        parent=None,
        launch_watcher=None,
        imagine_launch_watcher=None,
    ):
        """current_theme — callable без аргументов, возвращает имя
        текущей темы приложения (нужно для синхронизации палитры ComfyUI
        до старта). launch_watcher/imagine_launch_watcher — для подмены
        в тестах."""
        super().__init__(parent)
        self._view = view
        self._log_bridge = log_bridge
        self._current_theme = current_theme
        self.cfg = {}
        self.comfy_process = None
        self.imagine_process = None
        self._app_processes = {}
        self._pending_cfg = None
        self._pending_app_port = None
        self._pending_app_mode = None
        self._comfy_ready = False
        self._attached_port = None
        self._keep_comfy_on_failure = False

        self.launch_watcher = launch_watcher or LaunchWatcher(loc=loc, parent=self)
        self.launch_watcher.ready.connect(self.on_server_ready)
        self.launch_watcher.failed.connect(self.on_server_failed)
        self.launch_watcher.progress.connect(view.update_launch_progress)

        # Второй watcher включается в цепочку ТОЛЬКО для interface ==
        # "imagine": on_server_ready() либо сразу сообщает окну открыть
        # браузер на ComfyUI, либо сначала поднимает Imagine и ждёт его.
        self.imagine_launch_watcher = imagine_launch_watcher or ImagineLaunchWatcher(
            loc=loc, parent=self
        )
        self.imagine_launch_watcher.ready.connect(self.on_imagine_ready)
        self.imagine_launch_watcher.failed.connect(self.on_imagine_failed)
        self.imagine_launch_watcher.progress.connect(view.update_launch_progress)

    # -- состояние -------------------------------------------------------

    def is_comfy_running(self):
        if self.comfy_process is not None and self.comfy_process.is_running():
            return True
        return self._attached_port is not None and active_port(COMFYUI) == self._attached_port

    def running_port(self):
        """Порт ComfyUI, пока его процесс жив (для ResourceMonitor)."""
        if self.is_comfy_running():
            return self.cfg.get("port")
        return None

    # -- запуск ------------------------------------------------------------

    def launch(self, cfg):
        mode = cfg.get("interface")
        backend_port = (self.running_port() if self._comfy_ready else None) or active_port(COMFYUI)
        self._keep_comfy_on_failure = backend_port is not None
        self._pending_cfg = dict(cfg, port=backend_port) if backend_port is not None else cfg
        self._pending_app_port = self._pending_app_mode = None
        self.imagine_process = None
        running_app = self._app_processes.get(mode)
        if running_app is not None and running_app.is_running() and backend_port is not None:
            self.web_app_ready.emit(mode, running_app.port)
            return
        if mode in (IMAGINE, IMAGINE_PONY, IEDITOR) and backend_port is not None:
            existing_port = active_port(mode)
            if existing_port is not None:
                self._watch_existing_app(mode, existing_port)
                return
        if mode == IEDITOR:
            try:
                check_ieditor_port("127.0.0.1", cfg.get("ieditor", {}).get("port", 7865))
            except RuntimeError as exc:
                self._view.set_status(str(exc))
                return
        if backend_port is not None:
            self._use_existing_comfy(backend_port)
            return
        self.cfg = cfg
        self._attached_port = None
        self._comfy_ready = False
        try:
            launch_script = prepare_launch_script(
                cfg["root_path"], cfg["script"], build_extra_launch_args(cfg)
            )
        except OSError as e:
            log.exception("Не удалось подготовить скрипт запуска")
            self._view.set_status(
                self._view._tr("Не удалось подготовить скрипт запуска: {}").format(e)
            )
            return

        if cfg.get("sync_comfy_theme"):
            sync_comfyui_color_palette(cfg["root_path"], self._current_theme())

        self.comfy_process = ComfyProcess(
            cfg["root_path"], launch_script, self._log_bridge,
            env_overrides=cfg.get("env_vars"),
        )
        self.comfy_process.workload_port = cfg["port"]
        try:
            self.comfy_process.start()
        except WorkloadConflict as error:
            if error.mode == COMFYUI and error.port is not None:
                self._pending_cfg = dict(cfg, port=error.port)
                self._keep_comfy_on_failure = True
                self._use_existing_comfy(error.port)
            else:
                self._view.set_status(str(error))
            return
        except OSError as error:
            self._view.set_status(self._view._tr("Не удалось запустить ComfyUI: {}").format(error))
            return

        # Остаёмся на экране настроек — виден живой лог запуска, только
        # снизу появляется индикатор прогресса вместо отдельной страницы.
        self._view.show_launch_progress(
            self._view._tr("Запуск ComfyUI, ожидание сервера...")
        )
        self.launch_watcher.start(cfg["port"], self.comfy_process)

    def open_running_app(self, mode, port, comfy_port, cfg):
        if (comfy_port is not None and comfy_port != self._attached_port
                and (self.comfy_process is None or not self.comfy_process.is_running())):
            self._attached_port = comfy_port
            self.cfg = dict(cfg, port=comfy_port)
        self.web_app_ready.emit(mode, port)

    def _use_existing_comfy(self, port):
        if self._comfy_ready and self.is_comfy_running():
            self.on_server_ready()
            return
        self._attached_port = port
        self.cfg = self._pending_cfg
        self._view.show_launch_progress(self._view._tr("Запуск ComfyUI, ожидание сервера..."))
        self.launch_watcher.start(port, None)

    def _watch_existing_app(self, mode, port):
        if not self.is_comfy_running():
            self._attached_port = self._pending_cfg["port"]
            self.cfg = self._pending_cfg
        self._pending_app_port = port
        label = self._app_label(mode)
        self._view.show_launch_progress(
            self._view._tr(f"Запуск {label}, ожидание сервера...")
        )
        self.imagine_launch_watcher.start(port, None, label)

    @staticmethod
    def _app_label(mode):
        return {IMAGINE: "Imagine", IMAGINE_PONY: "Imagine Pony", IEDITOR: "IEditor"}[mode]

    def on_server_ready(self):
        log.info("Сервер ComfyUI поднялся")
        self._comfy_ready = True
        cfg = self._pending_cfg or self.cfg
        interface = cfg.get("interface")
        if interface not in (IMAGINE, IMAGINE_PONY, IEDITOR):
            self.comfy_ready.emit()
            return
        existing_port = active_port(interface)
        if existing_port is not None:
            self._watch_existing_app(interface, existing_port)
        elif interface == IMAGINE:
            self._start_imagine(cfg)
        elif interface == IMAGINE_PONY:
            self._start_imagine_pony(cfg)
        else:
            self._start_ieditor(cfg)

    def _start_imagine(self, cfg):
        imagine_cfg = cfg.get("imagine", {})
        port = imagine_cfg.get("port", 7860)
        process = ImagineProcess(
            host="127.0.0.1",
            port=port,
            comfy_host="127.0.0.1",
            comfy_port=cfg["port"],
            dev_mode=bool(imagine_cfg.get("dev_mode", False)),
            remote_port=cfg.get("remote", {}).get("port"),
        )
        self._start_app(IMAGINE, port, process)

    def _start_imagine_pony(self, cfg):
        port = cfg.get("imagine_pony", {}).get("port", 7862)
        process = ImaginePonyProcess(
            host="127.0.0.1", port=port, comfy_host="127.0.0.1", comfy_port=cfg["port"],
        )
        self._start_app(IMAGINE_PONY, port, process)

    def _start_ieditor(self, cfg):
        port = cfg.get("ieditor", {}).get("port", 7865)
        process = IEditorProcess(
            host="127.0.0.1", port=port, comfy_host="127.0.0.1", comfy_port=cfg["port"],
        )
        self._start_app(IEDITOR, port, process)

    def _start_app(self, mode, port, process):
        label = self._app_label(mode)
        self._pending_app_port = port
        self._pending_app_mode = mode
        self.imagine_process = process
        self._view.show_launch_progress(
            self._view._tr(f"Запуск {label}, ожидание сервера...")
        )
        try:
            process.start()
        except WorkloadConflict as error:
            if error.mode == mode and error.port is not None:
                self.imagine_process = None
                self._watch_existing_app(mode, error.port)
                return
            self.on_imagine_failed(str(error))
            return
        except (RuntimeError, OSError) as error:
            self.on_imagine_failed(self._view._tr(f"Не удалось запустить {label}: {{}}").format(error))
            return
        self._app_processes[mode] = process
        if mode == IMAGINE:
            self.imagine_launch_watcher.start(port, process)
        else:
            self.imagine_launch_watcher.start(port, process, label)

    def on_imagine_ready(self):
        self._view.hide_launch_progress()
        cfg = self._pending_cfg or self.cfg
        mode = cfg.get("interface")
        if mode not in (IEDITOR, IMAGINE_PONY):
            mode = IMAGINE
        default_port = {IEDITOR: 7865, IMAGINE_PONY: 7862}.get(mode, 7860)
        port = self._pending_app_port or cfg.get(mode, {}).get("port", default_port)
        self.web_app_ready.emit(mode, port)

    # -- сбои --------------------------------------------------------------

    def on_server_failed(self, message):
        self._comfy_ready = False
        if self.comfy_process and not self._keep_comfy_on_failure:
            self.comfy_process.stop()
        self._attached_port = None
        self._view.hide_launch_progress()
        self._view.set_status(message)
        self._view.set_server_running(False)

    def on_imagine_failed(self, message):
        self._stop_pending_app()
        if self.comfy_process and not self._keep_comfy_on_failure:
            self.comfy_process.stop()
            self._comfy_ready = False
        self._view.hide_launch_progress()
        self._view.set_status(message)
        if self._keep_comfy_on_failure and self.is_comfy_running():
            self._view.set_server_running(True, self.running_port())
        else:
            self._view.set_server_running(False)

    def _stop_pending_app(self):
        if self.imagine_process:
            self.imagine_process.stop()
            if not self.imagine_process.is_running():
                self._app_processes.pop(self._pending_app_mode, None)

    # -- отмена / остановка --------------------------------------------------

    def cancel(self):
        if self._keep_comfy_on_failure:
            self.launch_watcher.stop()
            self.imagine_launch_watcher.stop()
            self._stop_pending_app()
        else:
            self.stop_processes()
        self._view.hide_launch_progress()
        self._view.set_status(self._view._tr("Запуск отменён."))
        if self._keep_comfy_on_failure and self.is_comfy_running():
            self._view.set_server_running(True, self.running_port())
        else:
            self._view.set_server_running(False)

    def stop(self):
        """Остановка по просьбе пользователя (кнопка/трей): процессы +
        сброс статуса на странице настроек. Переключение страницы и
        выгрузку браузера делает окно."""
        complete = self.stop_processes(include_shared=True)
        self._view.hide_launch_progress()
        self._view.set_status("" if complete else self._view._tr("Не удалось остановить все процессы."))
        running = self.is_comfy_running()
        if running:
            self._view.set_server_running(True, self.running_port())
        else:
            self._view.set_server_running(False)

    def prepare_process_stop(self):
        """Pause GUI watchers before a process stop can run in a worker."""
        self.launch_watcher.stop()
        self.imagine_launch_watcher.stop()

    def stop_targets(self):
        """Modes whose processes belong to this controller, including cold starts."""
        return [mode for mode, process in self._owned_processes().items() if process.is_running()]

    def _owned_processes(self):
        processes = dict(self._app_processes)
        if self.imagine_process is not None and self.imagine_process not in processes.values():
            mode = self._pending_app_mode or IMAGINE
            processes[mode] = self.imagine_process
        if self.comfy_process is not None:
            processes[COMFYUI] = self.comfy_process
        return processes

    def stop_processes(self, include_shared=False, *, watchers_stopped=False):
        """Stop managed processes and preserve any that need another attempt."""
        if not watchers_stopped:
            self.prepare_process_stop()
        complete = True
        for mode, process in self._owned_processes().items():
            try:
                result = process.stop()
                complete = (result is not False and not process.is_running()) and complete
            except (OSError, RuntimeError, SubprocessError, psutil.Error):
                log.exception("Failed to stop %s", mode)
                complete = False
        if include_shared:
            for mode in (IMAGINE, IMAGINE_PONY, IEDITOR, COMFYUI):
                complete = stop_workload(mode, terminate_process_tree) and complete
        self._app_processes = {
            mode: process for mode, process in self._app_processes.items() if process.is_running()
        }
        if self.imagine_process is not None and not self.imagine_process.is_running():
            self.imagine_process = None
        if self._attached_port is not None and active_port(COMFYUI) != self._attached_port:
            self._attached_port = None
        if not self.is_comfy_running():
            self._comfy_ready = False
        return complete
