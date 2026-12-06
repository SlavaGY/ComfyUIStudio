"""
Характеризационные тесты MainWindow (launcher/ui/launcher_window.py) --
этап R0, после R4/R5 сокращены до того, что осталось ЗА окном: делегирование
контроллерам, переключение страниц, встроенный браузер, тема.

Цепочка запуска ComfyUI -> Imagine (откат, отмена, watcher'ы) с R5 живёт в
LaunchController и покрыта tests/launcher/test_launch_controller.py (тесты
перенесены оттуда без изменения ожиданий). Блок Remote с R4 — в
tests/launcher/test_remote_controller.py.

Как устроено. Реальное окно (QMainWindow + SettingsPage + BrowserPage +
QtWebEngine) здесь не создаётся: методы MainWindow копируются в обычный
класс-каркас (_make_window), а все зависимости -- settings_page,
browser_page, stack, контроллеры -- это MagicMock. Так тесты не требуют
QApplication. Модуль launcher_window импортируется лениво, внутри фикстуры:
он тянет QtWebEngine, а launcher/__init__.py намеренно ленивый.

Что НЕ проверяется: сам вид страниц, трей, тема, WebEngine.
"""

import inspect
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


@pytest.fixture
def lw():
    pytest.importorskip("PySide6.QtWebEngineWidgets")
    from comfyui_studio.launcher.ui import launcher_window

    return launcher_window


def _make_window(lw):
    # __init__ не копируем: он создаёт настоящие страницы и процессы.
    methods = {
        k: v
        for k, v in vars(lw.MainWindow).items()
        if inspect.isfunction(v) and not k.startswith("__")
    }
    win = type("MainWindowHarness", (), methods)()
    win.settings_page = MagicMock()
    win.browser_page = MagicMock()
    win.stack = MagicMock()
    win.theme_manager = MagicMock()
    win.config = MagicMock()
    win.config.cfg = {"port": 1111, "sync_comfy_theme": True}  # «живой» конфиг — НЕ для сессии
    win.launch_controller = MagicMock()
    win._browser_mode = "comfyui"
    win._quitting = False
    win._stop_confirmation_pending = False
    win._stop_queue_task = lw.BackgroundTask(spawn=lambda call: call())
    win._shutdown_pending = False
    win._shutdown_task = lw.BackgroundTask(spawn=lambda call: call())
    win._shutdown_remote_workloads = {}
    win.settings_page._tr.side_effect = lambda message: message
    win.launch_controller.is_comfy_running.return_value = False
    # снимок конфига текущей сессии ComfyUI (R7: окно читает его отсюда)
    win.launch_controller.cfg = {"port": 8188, "interface": "comfyui", "sync_comfy_theme": False}
    return win


@pytest.fixture
def win(lw):
    return _make_window(lw)


# -- делегирование контроллеру -------------------------------------------


def test_on_launch_delegates_to_controller(win):
    cfg = {"port": 9000}
    win._on_launch(cfg)
    win.launch_controller.launch.assert_called_once_with(cfg)


def test_open_existing_web_app_dispatches_to_the_appropriate_browser_controller(win):
    win.lm_studio_app = MagicMock()
    win._open_running_web_app("ieditor", 7905, 8188)
    win.launch_controller.open_running_app.assert_called_once_with("ieditor", 7905, 8188, win.config.cfg)

    win._open_running_web_app("lm_studio_app", 7904, None)
    win.lm_studio_app.open_running.assert_called_once_with(7904)
    win.lm_studio_app.start.assert_not_called()
    win.launch_controller.launch.assert_not_called()


def test_get_running_port_comes_from_controller(win):
    win.launch_controller.running_port.return_value = 8188
    assert win._get_running_port() == 8188
    win.launch_controller.running_port.return_value = None
    assert win._get_running_port() is None


@pytest.mark.parametrize(("queue", "confirmed", "expected"), [
    (SimpleNamespace(running=2, pending=5), False, "Выполняемые задания — 2. Ожидающие задания — 5."),
    (SimpleNamespace(running=0, pending=4), True, "Выполняемые задания — 0. Ожидающие задания — 4."),
    (None, False, "Не удалось получить состояние очереди"),
    (SimpleNamespace(running=0, pending=0), True, "Остановить общий сервер ComfyUI и зависимые приложения?"),
])
def test_stop_confirms_shared_queue_before_changing_anything(win, lw, monkeypatch, queue, confirmed, expected):
    calls = []
    client = MagicMock()
    client.return_value.get_queue.return_value = queue
    monkeypatch.setattr(lw, "ComfyAPIClient", client)
    win.launch_controller.running_port.return_value = 9077
    dialog = MagicMock()
    message_box = MagicMock(return_value=dialog)
    stop, cancel = object(), object()
    dialog.addButton.side_effect = [stop, cancel]
    dialog.clickedButton.return_value = stop if confirmed else cancel
    dialog.exec.side_effect = lambda: calls.append("confirm")
    monkeypatch.setattr(lw, "QMessageBox", message_box)
    win.browser_page.unload.side_effect = lambda: calls.append("unload")
    win.launch_controller.stop.side_effect = lambda: calls.append("stop")
    win.stack.setCurrentWidget.side_effect = lambda w: calls.append("show")

    win._stop_and_show_settings()

    client.return_value.get_queue.assert_called_once_with(port=9077)
    assert expected in message_box.call_args.args[2]
    dialog.setDefaultButton.assert_called_once_with(cancel)
    dialog.setEscapeButton.assert_called_once_with(cancel)
    assert calls == (["confirm", "unload", "stop", "show"] if confirmed else ["confirm"])
    assert not win._stop_confirmation_pending


def test_stop_uses_shared_port_if_the_desktop_has_not_attached(win, lw, monkeypatch):
    win.launch_controller.running_port.return_value = None
    win._confirm_stop_and_show_settings = MagicMock()
    client = MagicMock()
    monkeypatch.setattr(lw, "ComfyAPIClient", client)
    monkeypatch.setattr(lw, "active_port", lambda mode: 9077 if mode == "comfyui" else None)

    win._stop_and_show_settings()

    client.return_value.get_queue.assert_called_once_with(port=9077)


def test_show_settings_keep_running_reports_actual_state(win):
    win.launch_controller.is_comfy_running.return_value = True
    win._show_settings_keep_running()
    win.settings_page.set_server_running.assert_called_with(True, 8188)
    win.stack.setCurrentWidget.assert_called_with(win.settings_page)
    win.browser_page.unload.assert_not_called()
    win.launch_controller.stop.assert_not_called()

    win.launch_controller.is_comfy_running.return_value = False
    win._show_settings_keep_running()
    win.settings_page.set_server_running.assert_called_with(False, 8188)


# -- что делает окно, когда контроллер сообщил «готово» --------------------


def test_show_comfyui_browser_opens_embedded_browser(win):
    win._show_comfyui_browser()
    win.settings_page.hide_launch_progress.assert_called_once()
    win.browser_page.load.assert_called_once_with(8188)
    win.stack.setCurrentWidget.assert_called_once_with(win.browser_page)
    assert win._browser_mode == "comfyui"


@pytest.mark.parametrize("mode", ["imagine", "imagine_pony", "ieditor"])
def test_show_web_app_browser_enables_downloads_for_ieditor_only(win, mode):
    win._show_web_app_browser(mode, 7870)
    win.browser_page.load.assert_called_once_with(7870, allow_downloads=mode == "ieditor")
    win.stack.setCurrentWidget.assert_called_once_with(win.browser_page)


# -- тема ComfyUI ------------------------------------------------------------


def test_app_theme_applied_only_with_sync_enabled_and_comfy_running(win):
    win._on_app_theme_applied("dark")
    win.browser_page.apply_color_palette.assert_not_called()  # sync выключен

    win.launch_controller.cfg["sync_comfy_theme"] = True
    win._on_app_theme_applied("dark")
    win.browser_page.apply_color_palette.assert_not_called()  # ComfyUI не запущен

    win.launch_controller.is_comfy_running.return_value = True
    win._on_app_theme_applied("dark")
    win.browser_page.apply_color_palette.assert_called_once()


def test_sync_comfy_theme_after_each_successful_load(win):
    win._on_app_theme_applied = MagicMock()
    win._sync_comfy_theme_after_load(False)
    win._on_app_theme_applied.assert_not_called()
    win._sync_comfy_theme_after_load(True)
    win._on_app_theme_applied.assert_called_once_with(win.theme_manager.current_theme())


def test_lm_studio_ready_embeds_window_and_switches_page(win):
    win.lm_studio_page = MagicMock()
    win.showNormal = MagicMock()
    win.raise_ = MagicMock()
    win._show_lm_studio(1234567890123)
    win.lm_studio_page.load.assert_called_once_with(1234567890123)
    win.stack.setCurrentWidget.assert_called_once_with(win.lm_studio_page)


@pytest.mark.parametrize("needs_reload", [True, False])
def test_lm_studio_same_port_reopens_missing_or_crashed_page(win, needs_reload):
    win.lm_studio_browser_page = MagicMock()
    win.lm_studio_browser_page.needs_reload.return_value = needs_reload
    win._lm_studio_loaded_port = 7864
    win._show_lm_studio_app(7864)
    assert win.lm_studio_browser_page.load.call_count == int(needs_reload)
    win.stack.setCurrentWidget.assert_called_once_with(win.lm_studio_browser_page)


def test_lm_studio_failed_stop_allows_reopening_the_existing_web_server(win):
    win.lm_studio_browser_page = MagicMock()
    win.lm_studio_app = MagicMock(state="failed_active")
    win._on_lm_studio_app_state_changed("failed_active", "stop failed")
    win.settings_page.lm_studio_open_btn.setEnabled.assert_called_once_with(True)
    win._open_lm_studio()
    win.lm_studio_app.start.assert_called_once_with()


def test_lm_studio_stop_returns_to_settings_without_stopping_other_services(win):
    win.lm_studio_page = MagicMock()
    win.stack.currentWidget.return_value = win.lm_studio_page
    win._on_lm_studio_state_changed("stopped", "")
    win.stack.setCurrentWidget.assert_called_once_with(win.settings_page)
    win.launch_controller.stop.assert_not_called()


@pytest.fixture
def shutdown(win, lw, monkeypatch):
    for name in ("lm_studio", "lm_studio_app", "resource_monitor", "tray", "remote", "rvc", "rvc_browser_page"):
        setattr(win, name, MagicMock())
    win.showNormal = MagicMock()
    win.launch_controller.is_comfy_running.return_value = True
    win.launch_controller.running_port.return_value = 9077
    win.launch_controller.stop_targets.side_effect = lambda: ["comfyui"] if (
        win.launch_controller.stop_processes.call_count == 0
        or win.launch_controller.stop_processes.return_value is False
    ) else []
    win.launch_controller.stop_processes.return_value = True
    for controller in (win.lm_studio, win.lm_studio_app, win.rvc, win.remote):
        controller.stop_process.return_value = True
    win.remote.shutdown_pid.return_value = None
    monkeypatch.setattr(lw, "owned_workloads", lambda _pid, _previous: {})

    def close():
        event = MagicMock()
        win.closeEvent(event)
        return event.accept.called

    win.close = MagicMock(side_effect=close)
    client = MagicMock()
    client.return_value.get_queue.return_value = SimpleNamespace(running=2, pending=5)
    monkeypatch.setattr(lw, "ComfyAPIClient", client)
    dialog = MagicMock()
    accept, cancel, retry = object(), object(), object()
    dialog.addButton.side_effect = lambda text, _role: {
        "Отмена": cancel, "Вернуться в лаунчер": cancel, "Повторить": retry,
    }.get(text, accept)
    dialog.clickedButton.side_effect = lambda: (
        cancel if message_box.call_args.args[1] == "Не удалось завершить работу Studio" else accept
    )
    message_box = MagicMock(return_value=dialog)
    monkeypatch.setattr(lw, "QMessageBox", message_box)
    timer = MagicMock()
    application = MagicMock()
    monkeypatch.setattr(lw, "QTimer", timer)
    monkeypatch.setattr(lw, "QApplication", application)
    return SimpleNamespace(
        dialog=dialog, accept=accept, cancel=cancel, retry=retry, message_box=message_box,
        client=client.return_value, timer=timer, quit=application.instance().quit,
    )


def test_cancelled_restart_does_not_turn_the_next_tray_quit_into_a_restart(win, shutdown):
    shutdown.dialog.clickedButton.side_effect = [shutdown.cancel, shutdown.accept]
    win.restart_studio()

    assert shutdown.message_box.call_args.args[1] == "Перезапустить Studio"
    assert "Выполняемые задания — 2. Ожидающие задания — 5." in shutdown.message_box.call_args.args[2]
    win.lm_studio.stop_process.assert_not_called()
    win.launch_controller.stop_processes.assert_not_called()
    shutdown.timer.singleShot.assert_not_called()
    assert not win._quitting and not win._shutdown_pending

    shutdown.client.get_queue.return_value = None
    win._quit_from_tray()

    assert shutdown.message_box.call_args.args[1] == "Выйти из Studio"
    assert "Не удалось получить состояние очереди" in shutdown.message_box.call_args.args[2]
    assert [call.kwargs["port"] for call in shutdown.client.get_queue.call_args_list] == [9077, 9077]
    win.launch_controller.stop_processes.assert_called_once_with(watchers_stopped=True)
    shutdown.timer.singleShot.assert_called_once_with(400, shutdown.quit)


@pytest.mark.parametrize("blocked_controller", ["lm_studio", "lm_studio_app"])
def test_failed_lm_studio_shutdown_keeps_comfyui_and_drops_the_restart(win, shutdown, blocked_controller):
    blocking = getattr(win, blocked_controller)
    blocking.stop_process.return_value = False

    win.restart_studio()

    win.close.assert_not_called()
    win.launch_controller.stop_processes.assert_not_called()
    win.remote.stop_process.assert_not_called()
    win.browser_page.unload.assert_not_called()
    win.resource_monitor.stop.assert_not_called()
    win.tray.hide.assert_not_called()
    shutdown.timer.singleShot.assert_not_called()
    win.showNormal.assert_called_once_with()
    assert not win._quitting and not win._shutdown_pending

    blocking.stop_process.return_value = True
    win._quit_from_tray()
    shutdown.timer.singleShot.assert_called_once_with(400, shutdown.quit)


def test_confirmed_restart_releases_lm_studio_before_stopping_comfyui(win, shutdown):
    calls = []
    shutdown.dialog.exec.side_effect = lambda: calls.append("confirm")
    win.lm_studio.stop_process.side_effect = lambda: calls.append("native") or True
    win.lm_studio_app.stop_process.side_effect = lambda: calls.append("web") or True
    win.launch_controller.stop_processes.side_effect = lambda **_kwargs: calls.append("comfy") or True

    win.restart_studio()

    assert calls == ["confirm", "native", "web", "comfy"]
    shutdown.timer.singleShot.assert_called_once_with(400, win._relaunch_process)


def test_failed_comfy_stop_updates_partial_state_and_preserves_window(win, shutdown):
    win._browser_mode = "imagine"
    win.launch_controller.stop_targets.side_effect = [["imagine", "comfyui"], ["comfyui"]]
    win.launch_controller.stop_processes.return_value = False

    win.restart_studio()

    assert "Imagine, ComfyUI" in shutdown.message_box.call_args_list[0].args[2]
    assert shutdown.message_box.call_args.args[2] == "Остались запущенные процессы — ComfyUI."
    win.browser_page.unload.assert_called_once_with()
    win.lm_studio.finish_stop.assert_called_once_with(True)
    win.rvc.finish_stop.assert_called_once_with(True)
    win.settings_page.set_server_running.assert_called_once_with(True, 9077)
    win.resource_monitor.stop.assert_not_called()
    win.tray.hide.assert_not_called()
    win.close.assert_not_called()
    shutdown.timer.singleShot.assert_not_called()
    assert not win._quitting and not win._shutdown_pending


def test_retry_after_failed_restart_performs_an_ordinary_exit(win, shutdown):
    win.launch_controller.stop_targets.side_effect = [["comfyui"], ["comfyui"], ["comfyui"], []]
    win.launch_controller.stop_processes.side_effect = [False, True]
    shutdown.dialog.clickedButton.side_effect = [shutdown.accept, shutdown.retry, shutdown.accept]

    win.restart_studio()

    assert [call.args[1] for call in shutdown.message_box.call_args_list] == [
        "Перезапустить Studio", "Не удалось завершить работу Studio", "Выйти из Studio",
    ]
    assert win.launch_controller.stop_processes.call_count == 2
    shutdown.timer.singleShot.assert_called_once_with(400, shutdown.quit)


def test_shutdown_leaves_attached_comfy_running_and_lists_remote(win, lw, monkeypatch, shutdown):
    win.launch_controller.stop_targets.side_effect = None
    win.launch_controller.stop_targets.return_value = []
    win.remote.shutdown_pid.return_value = 42
    remote_identity = (43, 123.0, 7810)
    monkeypatch.setattr(lw, "owned_workloads", lambda pid, _previous: {"ieditor": remote_identity} if pid == 42 else {})
    stop_workload = MagicMock(return_value=True)
    monkeypatch.setattr(lw, "stop_workload", stop_workload)

    win.quit_studio()

    assert "IEditor (запущен через Remote)" in shutdown.message_box.call_args.args[2]
    assert "Подключённый сервер ComfyUI продолжит работу." in shutdown.message_box.call_args.args[2]
    shutdown.client.get_queue.assert_not_called()
    win.launch_controller.stop_processes.assert_called_once_with(watchers_stopped=True)
    win.remote.stop_process.assert_called_once_with()
    stop_workload.assert_called_once_with("ieditor", lw.terminate_process_tree, expected=remote_identity)


def test_duplicate_shutdown_is_ignored_while_a_worker_is_pending(win, lw, shutdown):
    pending = []
    win._shutdown_task = lw.BackgroundTask(spawn=pending.append)

    win.restart_studio()
    win.quit_studio()
    assert len(pending) == 1
    pending.pop()()  # Inspect and confirm.
    win._quit_from_tray()
    assert len(pending) == 1
    pending.pop()()  # LM Studio.
    win.quit_studio()
    assert len(pending) == 1
    pending.pop()()  # Owned processes and close.

    assert not pending
    shutdown.message_box.assert_called_once()
    shutdown.timer.singleShot.assert_called_once_with(400, win._relaunch_process)


def test_minimizing_to_tray_leaves_lm_studio_running(win):
    win._quitting = False
    win.lm_studio = MagicMock()
    win.tray = MagicMock()
    win.tray.supportsMessages.return_value = False
    win.hide = MagicMock()
    event = MagicMock()
    win.closeEvent(event)
    win.lm_studio.stop.assert_not_called()
    event.ignore.assert_called_once()
