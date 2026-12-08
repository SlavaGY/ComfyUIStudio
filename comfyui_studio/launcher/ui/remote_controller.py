"""
Контроллер Remote (этап R4): владеет процессом Remote, опросом его
готовности и вызовами его локального API из окна настроек.

Вынесено из MainWindow (launcher_window.py), где этот блок занимал ~180
строк и был единственным местом, делавшим HTTP-вызовы прямо в GUI-потоке.
Поведение сохранено (см. docs/history/baseline_R0.md §3), кроме одного
намеренного изменения: pairing, список устройств и отзыв
(call_local_api, таймаут 3 с на вызов) теперь выполняются в рабочем
потоке, а результат возвращается в GUI-поток сигналом. Раньше недоступный
или зависший Remote замораживал окно Studio на время таймаута (при отзыве
нескольких устройств — на время каждого вызова подряд).

Контроллер ничего не знает о виде страницы настроек: ему нужен только
объект `view` с методами set_remote_running_state / show_lan_url /
show_remote_pairing_code / show_remote_pairing_error /
set_remote_devices / show_remote_devices_error (это SettingsPage).

Устаревшие ответы отбрасываются: если за время запроса Remote был
остановлен или перезапущен, результат не показывается.
"""

from __future__ import annotations

import os
import threading
import urllib.error
from pathlib import Path

from PySide6 import QtCore
from PySide6.QtCore import QObject, QTimer, Signal

from ..core.background import BackgroundTask
from ..core.config import load_config
from ..core.constants import REMOTE_APPS_LOG_PATH
from ..core.logging_setup import log
from ..core.remote_net import (
    call_local_api,
    extract_error_detail,
    get_lan_ip,
    is_remote_available,
)
from ..core.remote_process import RemoteProcess
from ..core.ssh_setup import start_ssh_setup

READY_POLL_INTERVAL_MS = 300
READY_MAX_ATTEMPTS = 20  # ~6 секунд при шаге 300 мс

NOT_RUNNING_MESSAGE = "Remote не запущен -- включите удалённый доступ."

# Имя урезанной SSH-учётной записи -- то же, что по умолчанию в
# tools/ssh_setup/Setup-SshAccess.ps1 и в SSH_Proxy_Server_Setup.md.
SSH_USERNAME = "comfyui-ssh"
SSH_DEFAULT_PORT = 2222
SSH_PUSH_PATH = "/api/v1/remote/internal/ssh-config"


def _spawn_thread(fn):
    threading.Thread(target=fn, daemon=True).start()


class RemoteController(QObject):
    # Выполнить callable в потоке получателя (GUI). Сигнал, а не QTimer
    # .singleShot из рабочего потока: у того нет цикла событий.
    _result_ready = Signal(object)
    log_line = Signal(str)

    def __init__(self, view, parent=None, spawn=None, config=None, ssh_setup=None):
        """config — общий ConfigStore; без него (отдельное использование)
        конфиг читается с диска при каждом start(). ssh_setup — подмена
        start_ssh_setup() в тестах (запуск PS1 с UAC)."""
        super().__init__(parent)
        self._view = view
        self._config = config
        self._start_ssh_setup = ssh_setup or start_ssh_setup
        # Идущая настройка SSH и процесс Remote, для которого она запущена
        # (если Remote перезапустили -- результат устарел, см. ниже).
        self._ssh_worker = None
        self._ssh_proc = None
        # Подмена потока в тестах: spawn(fn) должен выполнить fn.
        self._spawn = spawn or _spawn_thread
        self.process = None
        self._ready_attempts = 0
        self._inflight = set()
        # R6: проверка «Remote поднялся» (HTTP, до 1 с) — в рабочем потоке.
        # spawn берётся лениво, чтобы подмена controller._spawn в тестах
        # действовала и здесь.
        self._ready_probe = BackgroundTask(self, spawn=lambda fn: self._spawn(fn))
        self._pc_status_push = BackgroundTask(self, spawn=lambda fn: self._spawn(fn))
        self._result_ready.connect(self._run_callback)
        self._app_log_path = Path(REMOTE_APPS_LOG_PATH)
        self._app_log_inode = None
        self._app_log_offset = 0
        try:
            stat = self._app_log_path.stat()
            self._app_log_inode = stat.st_ino
            self._app_log_offset = stat.st_size
        except OSError:
            pass
        self._app_log_timer = QtCore.QTimer(self)
        self._app_log_timer.setInterval(500)
        self._app_log_timer.timeout.connect(self._read_app_log)
        if QtCore.QCoreApplication.instance() is not None:
            self._app_log_timer.start()

    def _read_app_log(self):
        try:
            # Close the file after each poll so Remote can rotate it on Windows.
            with self._app_log_path.open("rb") as stream:
                stat = os.fstat(stream.fileno())
                if stat.st_ino != self._app_log_inode or stat.st_size < self._app_log_offset:
                    self._app_log_inode = stat.st_ino
                    self._app_log_offset = 0
                stream.seek(self._app_log_offset)
                chunk = stream.read(64 * 1024)
                last_newline = chunk.rfind(b"\n")
                if last_newline >= 0:
                    self._app_log_offset += last_newline + 1
                    text = chunk[:last_newline + 1].decode("utf-8", errors="replace")
                    self.log_line.emit(text.rstrip("\r\n"))
                elif chunk and len(chunk) == 64 * 1024:
                    self._app_log_offset += len(chunk)
        except OSError:
            pass

    # -- состояние -------------------------------------------------------

    def is_running(self):
        return self.process is not None and self.process.is_running()

    def monitored_comfy_port(self):
        return self.process.comfy_port if self.is_running() else None

    def publish_pc_status(self, stats):
        proc = self.process
        if proc is None or not proc.is_running():
            return
        snapshot = dict(stats)
        self._pc_status_push.run(
            lambda: call_local_api(
                proc.port, "POST", "/api/v1/remote/internal/pc-status", snapshot,
                timeout=1.0, headers={"X-Studio-Telemetry": proc.telemetry_key},
            ),
            self._on_pc_status_pushed,
        )

    @staticmethod
    def _on_pc_status_pushed(_result, error):
        if error is not None:
            log.debug("Снимок состояния ПК не отправлен: %s", error)

    # -- запуск / остановка / готовность ----------------------------------

    def start(self):
        # История (2026-09-06): настройки Remote автосохраняются из диалога
        # и окно держало устаревший снимок, поэтому конфиг перечитывался
        # с диска -- но диск мог отставать от формы на дебаунс (400 мс).
        # С R7 берём актуальный снимок из общего ConfigStore (диалог перед
        # включением Remote сам вызывает flush()).
        fresh_cfg = self._config.cfg if self._config is not None else load_config()
        remote_cfg = fresh_cfg.get("remote", {})
        port = remote_cfg.get("port", 7861)
        host = remote_cfg.get("host", "127.0.0.1")
        imagine_port = fresh_cfg.get("imagine", {}).get("port")
        imagine_pony_port = fresh_cfg.get("imagine_pony", {}).get("port")
        try:
            self.process = RemoteProcess(
                host=host,
                port=port,
                comfy_host="127.0.0.1",
                comfy_port=fresh_cfg.get("port"),
                imagine_port=imagine_port,
                imagine_pony_port=imagine_pony_port,
                lm_studio_port=(fresh_cfg.get("lm_studio") or {}).get("ui_port", 7864),
                ieditor_port=(fresh_cfg.get("ieditor") or {}).get("port", 7865),
            )
            self.process.start()
        except RuntimeError as e:
            log.error("Не удалось запустить Remote: %s", e)
            self.process = None
            self._view.set_remote_running_state(False, error=str(e))
            return
        self._ready_attempts = 0
        QTimer.singleShot(READY_POLL_INTERVAL_MS, self._poll_ready)

    def stop(self):
        self.prepare_stop()
        return self.finish_stop(self.stop_process())

    def shutdown_pid(self):
        return self.process.proc.pid if self.is_running() else None

    def prepare_stop(self):
        self._inflight.clear()  # ответы уже летящих запросов станут устаревшими
        self._ready_probe.cancel()
        self._pc_status_push.cancel()
        if self._ssh_worker is not None:
            self._ssh_worker = None
            self._ssh_proc = None
            self._view.set_remote_ssh_busy(False)

    def stop_process(self):
        if self.process is not None:
            self.process.stop()
            return not self.process.is_running()
        return True

    def finish_stop(self, complete):
        if not complete:
            self._view.set_remote_running_state(True)
            log.error("Failed to stop Remote; the process is still available for a retry")
            return False
        self.process = None
        self._view.set_remote_running_state(False)
        return True

    def on_enable_toggled(self, enabled: bool):
        if enabled:
            if self.process is None:
                self.start()
        else:
            self.stop()

    def _poll_ready(self):
        """Простой опрос готовности без отдельного класса-watcher —
        пользователь и так ждёт, глядя на статус в настройках. Проверка
        порта (HTTP, таймаут 1 с) идёт в рабочем потоке (R6); следующий
        опрос планируется после ответа, поэтому попытки не копятся, а
        счётчик считает завершённые неудачные проверки, как и раньше."""
        if self.process is None:
            return
        if not self.process.is_running():
            code = self.process.exit_code()
            log.error("Процесс Remote завершился раньше времени, код выхода: %s", code)
            self._view.set_remote_running_state(
                False,
                error=f"процесс неожиданно завершился (код выхода {code}), подробности в логе",
            )
            self.process = None
            return
        proc = self.process
        port = proc.port
        self._ready_probe.run(
            lambda: is_remote_available(port),
            lambda result, error: self._on_ready_probe(proc, result, error),
        )

    def _on_ready_probe(self, proc, available, error):
        if self.process is not proc:
            return  # Remote остановили или перезапустили за время проверки
        if error is not None:
            log.warning("Ошибка проверки готовности Remote: %s", error)
            available = False
        if available:
            self._view.set_remote_running_state(True)
            # Если Remote слушает не только localhost, подсказываем готовый
            # адрес для телефона вместо ручного поиска LAN-IP.
            if proc.host != "127.0.0.1":
                lan_ip = get_lan_ip()
                url = f"http://{lan_ip}:{proc.port}/" if lan_ip else None
                self._view.show_lan_url(url)
            else:
                self._view.show_lan_url(None)
            return
        self._ready_attempts += 1
        if self._ready_attempts >= READY_MAX_ATTEMPTS:
            self._view.set_remote_running_state(
                False, error="не поднялся вовремя, подробности в логе"
            )
            return
        QTimer.singleShot(READY_POLL_INTERVAL_MS, self._poll_ready)

    # -- локальный API: pairing / устройства -------------------------------

    def request_pairing(self):
        if not self.is_running():
            self._view.show_remote_pairing_error(NOT_RUNNING_MESSAGE)
            return
        port = self.process.port
        self._run_async(
            "pair",
            lambda: call_local_api(port, "POST", "/api/v1/remote/pair/start"),
            self._on_pairing_done,
        )

    def refresh_devices(self):
        if not self.is_running():
            self._view.show_remote_devices_error(NOT_RUNNING_MESSAGE)
            return
        port = self.process.port
        self._run_async(
            "devices",
            lambda: call_local_api(port, "GET", "/api/v1/remote/devices"),
            self._on_devices_done,
        )

    def revoke(self, device_ids: list):
        if not self.is_running():
            self._view.show_remote_devices_error(NOT_RUNNING_MESSAGE)
            return
        port = self.process.port
        ids = list(device_ids)

        def work():
            # Первая же ошибка прерывает отзыв (как и раньше).
            for device_id in ids:
                call_local_api(port, "POST", f"/api/v1/remote/devices/{device_id}/revoke")

        self._run_async("revoke", work, self._on_revoke_done)

    def _on_pairing_done(self, result, error):
        if error is None:
            try:
                code, expires_at, attempts_left = (
                    result["code"], result["expires_at"], result["attempts_left"],
                )
            except (KeyError, TypeError):
                error = ValueError(f"неожиданный ответ Remote: {result!r}")
        if error is not None:
            self._view.show_remote_pairing_error(self._describe_error(error))
            return
        self._view.show_remote_pairing_code(code, expires_at, attempts_left)

    def _on_devices_done(self, result, error):
        if error is not None:
            self._view.show_remote_devices_error(self._describe_error(error))
            return
        self._view.set_remote_devices(result or [])

    def _on_revoke_done(self, _result, error):
        if error is not None:
            self._view.show_remote_devices_error(self._describe_error(error))
            return
        self.refresh_devices()

    @staticmethod
    def _describe_error(error) -> str:
        if isinstance(error, urllib.error.HTTPError):  # подкласс URLError — первым
            return extract_error_detail(error)
        return str(error)

    # -- SSH-доступ вне дома (этап 3 аудита) --------------------------------

    def request_ssh_setup(self):
        """Кнопка «Настроить SSH-доступ»: PS1 с повышением прав -> выбор
        адреса -> POST /internal/ssh-config в Remote. Remote нужен
        запущенным ДО запуска скрипта: иначе ключ уже будет создан (а
        старый на телефоне -- сломан), а доставить его будет некуда."""
        if not self.is_running():
            self._view.show_remote_ssh_error(NOT_RUNNING_MESSAGE)
            return
        if self._ssh_worker is not None:
            return  # настройка уже идёт (двойной клик)
        fresh_cfg = self._config.cfg if self._config is not None else load_config()
        remote_cfg = fresh_cfg.get("remote", {})
        try:
            ssh_port = int(remote_cfg.get("ssh_port", SSH_DEFAULT_PORT))
        except (TypeError, ValueError):
            ssh_port = SSH_DEFAULT_PORT
        proc = self.process
        self._view.set_remote_ssh_busy(True)
        worker = self._start_ssh_setup(SSH_USERNAME, ssh_port, "127.0.0.1", proc.port)
        self._ssh_worker = worker
        self._ssh_proc = proc
        worker.succeeded.connect(self._on_ssh_setup_succeeded)
        worker.failed.connect(self._on_ssh_setup_failed)

    def _ssh_setup_is_current(self) -> bool:
        """False, если Remote остановили/перезапустили за время настройки
        (UAC и сам скрипт идут десятки секунд)."""
        return self._ssh_worker is not None and self._ssh_proc is self.process

    def _on_ssh_setup_failed(self, message):
        if not self._ssh_setup_is_current():
            return
        self._ssh_worker = None
        self._ssh_proc = None
        self._view.show_remote_ssh_error(str(message))

    def _on_ssh_setup_succeeded(self, result):
        if not self._ssh_setup_is_current():
            return
        proc = self._ssh_proc
        self._ssh_worker = None
        self._ssh_proc = None
        try:
            username = str(result["username"])
            ssh_port = int(result["ssh_port"])
            private_key = result["private_key"]
            if not isinstance(private_key, str) or not private_key.strip():
                raise ValueError("пустой ключ")
        except (KeyError, TypeError, ValueError) as e:
            # Само значение ключа в сообщение не включаем.
            self._view.show_remote_ssh_error(
                f"неожиданный результат скрипта настройки ({type(e).__name__})"
            )
            return
        candidates = [
            str(a).strip() for a in (result.get("ipv6_candidates") or []) if str(a).strip()
        ]
        # Глобальные адреса (2000::/3) выше: fc00::/7 и прочее снаружи не работает.
        candidates.sort(key=lambda a: not a.startswith(("2", "3")))
        warnings = [str(w) for w in (result.get("warnings") or [])]
        # Отмена выбора адреса не отменяет сам ключ: скрипт уже заменил его
        # на сервере. Поэтому и в этом случае пушим (с пустым host), а
        # телефон профиль получит после повторной настройки с адресом.
        host = self._view.choose_remote_ssh_host(candidates) or ""
        payload = {
            "username": username,
            "ssh_port": ssh_port,
            "host": host,
            "private_key": private_key,
        }
        port = proc.port
        self._view.set_remote_ssh_busy(True)
        self._run_async(
            "ssh_push",
            lambda: call_local_api(port, "POST", SSH_PUSH_PATH, json_body=payload),
            lambda res, err: self._on_ssh_push_done(host, warnings, res, err),
        )

    def _on_ssh_push_done(self, host, warnings, result, error):
        if error is None:
            try:
                key_version = int(result["key_version"])
            except (KeyError, TypeError, ValueError):
                error = ValueError(f"неожиданный ответ Remote: {result!r}")
        if error is not None:
            self._view.show_remote_ssh_error(self._describe_error(error))
            return
        self._view.show_remote_ssh_result(host, key_version, warnings)

    # -- рабочий поток -----------------------------------------------------

    def _run_async(self, key, work, on_done):
        """Выполняет work() в рабочем потоке; on_done(result, error)
        вызывается в GUI-потоке. Повторный запрос того же вида, пока
        предыдущий не завершён, игнорируется (двойной клик)."""
        if key in self._inflight:
            return
        self._inflight.add(key)
        proc = self.process

        def runner():
            try:
                result, error = work(), None
            except Exception as e:  # noqa: BLE001 — любая ошибка уходит в UI текстом
                result, error = None, e
            try:
                self._result_ready.emit(
                    lambda: self._finish(key, proc, on_done, result, error)
                )
            except RuntimeError:
                pass  # контроллер уже удалён (окно закрыто) — показывать некому

        self._spawn(runner)

    def _finish(self, key, proc, on_done, result, error):
        if self.process is not proc or key not in self._inflight:
            return  # Remote остановили/перезапустили за время запроса
        self._inflight.discard(key)
        on_done(result, error)

    def _run_callback(self, callback):
        callback()
