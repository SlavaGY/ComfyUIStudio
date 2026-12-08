"""Домашний экран лаунчера: запуск/остановка ComfyUI, живой лог, запуск
остальных инструментов комплекта, кнопка "Settings..." открывающая
единое дерево настроек.

Вынесено из comfyui_launcher.py (этап 1 дорожной карты). Этап 4
("Единое дерево настроек") убрал отсюда все поля конфигурации (тема,
язык, папка ComfyUI, порт, скрипт, аргументы командной строки) — они
переехали в отдельный AppSettingsDialog (см. ui/settings/
app_settings_dialog.py), эта страница больше не смешивает "домашний
экран запуска" и "настройки", как раньше. Сам класс LaunchArgsDialog
удалён отсюда целиком — его содержимое стало разделом "Arguments"
ComfyUISettingsPage (ui/settings/comfyui_page.py).
"""

import gc

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from comfyui_studio.studio_appearance import GLASS_CITY, LEGACY, interface_mode
from comfyui_studio.themes.theme_manager import ThemeManager

from ..core.background import BackgroundTask
from ..core.config import validate_portable_root
from ..core.config_store import ConfigStore
from ..core.external_apps import (
    EXTERNAL_APPS,
    ExternalApp,
    launch_external_app,
    resolve_external_launch,
)
from ..core.launch_mode import (
    COMFYUI,
    IEDITOR,
    IMAGINE,
    IMAGINE_PONY,
    LM_STUDIO,
    LM_STUDIO_APP,
    MODES,
    is_comfy_family,
    is_lm_studio_mode,
    is_rvc_mode,
    mode_label,
    normalize_mode,
)
from ..core.logging_setup import log
from ..core.rvc_process import is_port_in_use
from ..core.workloads import active_port, active_ports
from ..integration.tool_registry import IN_PROCESS_WINDOW_FACTORIES, ON_CLOSE_CALLBACKS
from .settings.app_settings_dialog import AppSettingsDialog
from .widgets.log_panel import LogPanel
from .widgets.resource_bar import ResourceBar
from .widgets.studio_dashboard import StudioDashboard

_WEB_APP_MODES = (IMAGINE, IMAGINE_PONY, IEDITOR, LM_STUDIO_APP)


def _find_ready_web_apps():
    ports = active_ports()
    # The servers listen after startup. Check TCP so this poll does not
    # produce an HTTP access-log entry on every refresh.
    return ports.get(COMFYUI), {
        mode: ports[mode]
        for mode in _WEB_APP_MODES
        if mode in ports and is_port_in_use(ports[mode])
    }


class SettingsPage(QWidget):
    launch_requested = Signal(dict)
    web_app_open_requested = Signal(str, int, object)
    stop_requested = Signal()
    cancel_requested = Signal()
    # Режим запуска (список рядом с «Запустить»): сменился / запуск RVC-режима.
    # Для comfyui/imagine/imagine_pony «Запустить» работает как раньше
    # (launch_requested), для режимов Ultimate RVC -- rvc_launch_requested(mode).
    mode_changed = Signal(str)
    rvc_launch_requested = Signal(str)
    rvc_open_requested = Signal()
    rvc_stop_requested = Signal()
    lm_studio_launch_requested = Signal()
    lm_studio_app_launch_requested = Signal()
    lm_studio_open_requested = Signal()
    lm_studio_stop_requested = Signal()
    language_changed = Signal(str)
    # НОВОЕ: Studio-wide выход/перезапуск, см. ui/settings/advanced_page.py
    # (кнопки "Application") и MainWindow.quit_studio()/restart_studio()
    # в launcher_window.py.
    quit_studio_requested = Signal()
    restart_studio_requested = Signal()
    # НОВОЕ (Remote, этап 1 дорожной карты) -- чистая ретрансляция тех же
    # сигналов AppSettingsDialog.remote_* дальше вверх, к MainWindow
    # (launcher_window.py), которому и принадлежит RemoteProcess (см.
    # докстринг RemoteSettingsPage про разделение "страница просит --
    # MainWindow делает").
    remote_enable_toggled = Signal(bool)
    remote_pairing_requested = Signal()
    remote_ssh_setup_requested = Signal()
    remote_refresh_devices_requested = Signal()
    remote_revoke_requested = Signal(list)

    def __init__(self, cfg, theme_manager: ThemeManager, loc=None, parent=None):
        """cfg — общий ConfigStore (или dict — тогда страница заводит свой)."""
        super().__init__(parent)
        self.config = cfg if isinstance(cfg, ConfigStore) else ConfigStore(initial=cfg)
        cfg = self.config.cfg
        self.theme_manager = theme_manager
        self.loc = loc
        # Держит живые ссылки на окна остальных инструментов комплекта,
        # открытые В ЭТОМ ЖЕ процессе (см. IN_PROCESS_WINDOW_FACTORIES) --
        # без этого объект окна был бы собран сборщиком мусора Python сразу
        # после выхода из _launch_external() и окно бы тут же закрылось.
        #
        # ВАЖНО: раньше запись из этого словаря никогда не удалялась --
        # окно (а с ним и всё, что оно загрузило в память, для PromptVault
        # это модели torch/transformers) жило до самого закрытия ВСЕГО
        # приложения, даже если пользователь закрывал только окно
        # инструмента крестиком. См. _open_in_process_window() ниже --
        # там теперь окно реально уничтожается по закрытию и запись
        # удаляется из кэша, а не просто "скрывается" навсегда.
        self._child_windows: dict = {}
        self._comfy_busy = False
        self._comfy_launching = False
        self._invalid_comfy_root = None
        self._shared_comfy_port = None
        self._rvc_busy = False
        self._lm_studio_busy = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._views = QStackedWidget()
        outer.addWidget(self._views)
        self._legacy = QWidget()
        self._views.addWidget(self._legacy)
        root = QVBoxLayout(self._legacy)
        self._legacy_layout = root

        # Полоса "ComfyUI уже запущен" — видна только пока процесс жив,
        # и именно тут разведены по смыслу кнопки "Настройки" и "Стоп":
        # эта страница сама по себе больше не останавливает сервер.
        self.running_bar = QWidget()
        running_row = QHBoxLayout(self.running_bar)
        running_row.setContentsMargins(0, 0, 0, 0)
        self.running_label = QLabel(self._tr("ComfyUI уже запущен"))
        self.running_label.setStyleSheet("color: #6fbf73; font-weight: bold;")
        running_row.addWidget(self.running_label)
        running_row.addStretch(1)
        self.stop_running_btn = QPushButton(self._tr("Остановить ComfyUI"))
        self.stop_running_btn.clicked.connect(self.stop_requested.emit)
        running_row.addWidget(self.stop_running_btn)
        root.addWidget(self.running_bar)
        self.running_bar.setVisible(False)

        # Такая же полоса для Ultimate RVC (он работает независимо от ComfyUI).
        self.rvc_running_bar = QWidget()
        rvc_running_row = QHBoxLayout(self.rvc_running_bar)
        rvc_running_row.setContentsMargins(0, 0, 0, 0)
        self.rvc_running_label = QLabel("")
        self.rvc_running_label.setStyleSheet("color: #6fbf73; font-weight: bold;")
        rvc_running_row.addWidget(self.rvc_running_label)
        rvc_running_row.addStretch(1)
        self.rvc_open_btn = QPushButton(self._tr("Открыть"))
        self.rvc_open_btn.clicked.connect(self.rvc_open_requested.emit)
        rvc_running_row.addWidget(self.rvc_open_btn)
        self.rvc_stop_btn = QPushButton(self._tr("Остановить"))
        self.rvc_stop_btn.clicked.connect(self.rvc_stop_requested.emit)
        rvc_running_row.addWidget(self.rvc_stop_btn)
        root.addWidget(self.rvc_running_bar)
        self.rvc_running_bar.setVisible(False)

        self.lm_studio_running_bar = QWidget()
        lm_row = QHBoxLayout(self.lm_studio_running_bar)
        lm_row.setContentsMargins(0, 0, 0, 0)
        self.lm_studio_running_label = QLabel()
        lm_row.addWidget(self.lm_studio_running_label)
        lm_row.addStretch(1)
        self.lm_studio_open_btn = QPushButton(self._tr("Открыть"))
        self.lm_studio_open_btn.clicked.connect(self.lm_studio_open_requested.emit)
        lm_row.addWidget(self.lm_studio_open_btn)
        self.lm_studio_stop_btn = QPushButton(self._tr("Остановить"))
        self.lm_studio_stop_btn.clicked.connect(self.lm_studio_stop_requested.emit)
        lm_row.addWidget(self.lm_studio_stop_btn)
        root.addWidget(self.lm_studio_running_bar)
        self.lm_studio_running_bar.hide()

        self.web_apps_row = QWidget()
        web_apps_layout = QHBoxLayout(self.web_apps_row)
        web_apps_layout.setContentsMargins(0, 0, 0, 0)
        self.web_apps_label = QLabel(self._tr("Запущенные подприложения"))
        self.web_apps_label.setWordWrap(True)
        web_apps_layout.addWidget(self.web_apps_label, 1)
        self.web_apps_combo = QComboBox()
        self.web_apps_combo.setAccessibleName(self.web_apps_label.text())
        web_apps_layout.addWidget(self.web_apps_combo)
        self.web_apps_open_btn = QPushButton(self._tr("Открыть"))
        self.web_apps_open_btn.clicked.connect(self._open_selected_web_app)
        web_apps_layout.addWidget(self.web_apps_open_btn)
        root.addWidget(self.web_apps_row)
        self.web_apps_row.hide()

        self._web_apps_task = BackgroundTask(self)
        self._web_apps_timer = QTimer(self, interval=1500)
        self._web_apps_timer.timeout.connect(self._poll_web_apps)
        self._web_app_to_open = None

        # Единое дерево настроек (этап 4) -- построено сразу, а не лениво
        # по первому открытию: General-страница внутри должна быть готова
        # ловить theme_changed_externally/language_changed_externally с
        # самого старта приложения, даже если пользователь ни разу не
        # открывал "Settings..." — точно так же, как раньше были всегда
        # готовы theme_combo/language_combo прямо на этом экране.
        self.settings_dialog = AppSettingsDialog(
            self.config,
            theme_manager,
            loc,
            parent=self,
        )
        self.settings_dialog.language_changed.connect(self.language_changed.emit)
        self.settings_dialog.quit_studio_requested.connect(self.quit_studio_requested.emit)
        self.settings_dialog.restart_studio_requested.connect(self.restart_studio_requested.emit)
        self.settings_dialog.remote_enable_toggled.connect(self.remote_enable_toggled.emit)
        self.settings_dialog.remote_pairing_requested.connect(self.remote_pairing_requested.emit)
        self.settings_dialog.remote_ssh_setup_requested.connect(
            self.remote_ssh_setup_requested.emit
        )
        self.settings_dialog.remote_refresh_devices_requested.connect(
            self.remote_refresh_devices_requested.emit
        )
        self.settings_dialog.remote_revoke_requested.connect(self.remote_revoke_requested.emit)

        settings_row = QHBoxLayout()
        settings_row.setContentsMargins(0, 0, 0, 0)
        self.settings_btn = QPushButton(self._tr("Настройки..."))
        self.settings_btn.clicked.connect(self._open_settings_dialog)
        settings_row.addWidget(self.settings_btn)
        settings_row.addStretch(1)
        root.addLayout(settings_row)

        # -- Другие инструменты комплекта: запускаются как отдельные,
        # независимые процессы (см. ExternalApp/launch_external_app выше).
        # Путь к ним не настраивается — оба поставляются в одном архиве
        # с лаунчером, в фиксированной подпапке tools/.
        self.tools_box = QGroupBox(self._tr("Другие инструменты"))
        self._tools_layout = QGridLayout(self.tools_box)
        self._tool_cards = []
        self._tool_names = []
        self.external_status_labels = {}
        self.external_launch_btns = {}
        for index, app in enumerate(EXTERNAL_APPS):
            card = QWidget()
            card.setObjectName("toolCard")
            card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(0, 0, 0, 0)
            row = QHBoxLayout()
            name = QLabel(app.label)
            self._tool_names.append(name)
            row.addWidget(name)
            row.addStretch(1)

            launch_btn = QPushButton(self._tr("Запустить"))
            launch_btn.clicked.connect(
                lambda _checked=False, a=app: self._launch_external(a)
            )
            row.addWidget(launch_btn)
            self.external_launch_btns[app.subdir] = launch_btn

            card_layout.addLayout(row)

            status_label = QLabel("")
            status_label.setWordWrap(True)
            self.external_status_labels[app.subdir] = status_label
            card_layout.addWidget(status_label)
            self._tools_layout.addWidget(card, index, 0)
            self._tool_cards.append(card)

        root.addWidget(self.tools_box)
        self._refresh_external_status()

        notice = QWidget()
        self._notice_layout = QVBoxLayout(notice)
        self._notice_layout.setContentsMargins(0, 0, 0, 0)
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #d9534f;")
        self.status_label.setWordWrap(True)
        self._notice_layout.addWidget(self.status_label)
        root.addWidget(notice)

        self.log_panel = LogPanel(loc)
        self.log_panel.setMinimumHeight(160)
        root.addWidget(self.log_panel, 1)

        self.resource_bar = ResourceBar(loc=self.loc)
        root.addWidget(self.resource_bar)

        # Полоса прогресса запуска — вместо отдельного экрана "Ожидание".
        # Остаёмся на экране настроек, чтобы был виден живой лог сверху.
        self.progress_row = QWidget()
        progress_layout = QHBoxLayout(self.progress_row)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        self.progress_status_label = QLabel("")
        progress_layout.addWidget(self.progress_status_label)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedWidth(200)
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addStretch(1)
        self.cancel_launch_btn = QPushButton(self._tr("Отмена"))
        self.cancel_launch_btn.clicked.connect(self.cancel_requested.emit)
        progress_layout.addWidget(self.cancel_launch_btn)
        root.addWidget(self.progress_row)
        self.progress_row.setVisible(False)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.addStretch(1)
        # Выбор того, что запускать (раньше -- радиокнопки в настройках
        # ComfyUI, без Ultimate RVC). Хранится в cfg["interface"].
        self.mode_combo = QComboBox()
        self._fill_mode_combo(normalize_mode(cfg.get("interface")))
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        btn_row.addWidget(self.mode_combo)
        self.launch_btn = QPushButton(self._tr("Запустить"))
        self.launch_btn.setObjectName("studioLaunch")
        self.launch_btn.setDefault(True)
        self.launch_btn.clicked.connect(self._on_launch)
        btn_row.addWidget(self.launch_btn)
        self.choose_comfy_root_btn = QPushButton(self._tr("Выбрать папку ComfyUI Portable"))
        self.choose_comfy_root_btn.setObjectName("studioLaunch")
        self.choose_comfy_root_btn.clicked.connect(self._choose_comfy_root)
        btn_row.addWidget(self.choose_comfy_root_btn)
        root.addLayout(btn_row)

        self.dashboard = StudioDashboard(loc)
        self._views.addWidget(self.dashboard)
        self._interface_mode = LEGACY
        self._sections = {
            "comfy": self.running_bar,
            "rvc": self.rvc_running_bar,
            "lm": self.lm_studio_running_bar,
            "web_apps": self.web_apps_row,
            "settings": settings_row,
            "tools": self.tools_box,
            "notice": notice,
            "log": self.log_panel,
            "resources": self.resource_bar,
            "progress": self.progress_row,
            "launch": btn_row,
        }
        self.config.changed.connect(self._apply_interface)
        self._apply_interface(cfg)

    def _apply_interface(self, cfg):
        mode = interface_mode(cfg.get("studio_interface"))
        if mode != self._interface_mode:
            previous = self._interface_mode
            self._interface_mode = mode
            visible = {
                name: not item.isHidden()
                for name, item in self._sections.items()
                if isinstance(item, QWidget)
            }
            # Taking the items detaches the shared button layouts for reuse.
            if previous == LEGACY:
                while self._legacy_layout.count():
                    self._legacy_layout.takeAt(0)
            else:
                self.dashboard.clear()
                visible["resources"] = True

            if mode == LEGACY:
                for name, item in self._sections.items():
                    if isinstance(item, QHBoxLayout):
                        self._legacy_layout.addLayout(item)
                    else:
                        self._legacy_layout.addWidget(item, int(name == "log"))
            else:
                self.dashboard.arrange(mode, self._sections)
                visible["resources"] = False
            for name, shown in visible.items():
                self._sections[name].setVisible(shown)
            self._arrange_tools(mode)
            self._views.setCurrentWidget(self._legacy if mode == LEGACY else self.dashboard)
        self._configure_dashboard_motion()
        self._refresh_launch_btn()

    def _arrange_tools(self, mode):
        columns = 2 if mode == GLASS_CITY else 1
        self._tools_layout.setColumnStretch(0, 1)
        self._tools_layout.setColumnStretch(1, int(columns == 2))
        for name in self._tool_names:
            name.setWordWrap(mode != LEGACY)
        for index, card in enumerate(self._tool_cards):
            self._tools_layout.removeWidget(card)
            row, column = divmod(index, columns)
            self._tools_layout.addWidget(card, row, column)
            padding = 7 if mode != LEGACY else 0
            card.layout().setContentsMargins(padding, padding, padding, padding)

    def _configure_dashboard_motion(self):
        self.dashboard.configure(
            self.config.get("studio_motion", True), not self.progress_row.isHidden()
        )

    def showEvent(self, event):
        super().showEvent(event)
        self._web_apps_timer.start()
        self._poll_web_apps()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._web_apps_timer.stop()
        self._web_apps_task.cancel()
        self._web_app_to_open = None
        self.web_apps_open_btn.setEnabled(True)

    def _poll_web_apps(self):
        self._web_apps_task.run(_find_ready_web_apps, self._update_web_apps)

    def _open_selected_web_app(self):
        self._web_app_to_open = self.web_apps_combo.currentData()
        if self._web_app_to_open is not None:
            self.web_apps_open_btn.setEnabled(False)
            self._web_apps_task.cancel()
            self._poll_web_apps()

    def _update_web_apps(self, result, error):
        pending = self._web_app_to_open
        self._web_app_to_open = None
        self.web_apps_open_btn.setEnabled(True)
        comfy_port, apps = result if error is None else (None, {})
        self._shared_comfy_port = comfy_port
        self._refresh_launch_btn()
        # The local LM Studio bar already offers Open for an attached chat.
        available = tuple(mode for mode in apps if mode != LM_STUDIO_APP or not self._lm_studio_busy)
        before = tuple(self.web_apps_combo.itemData(i) for i in range(self.web_apps_combo.count()))
        if available != before:
            selected = self.web_apps_combo.currentData()
            self.web_apps_combo.clear()
            for mode in available:
                self.web_apps_combo.addItem(self._tr(mode_label(mode)), mode)
            self.web_apps_combo.setCurrentIndex(max(0, self.web_apps_combo.findData(selected)))
        self.web_apps_row.setVisible(bool(available))
        if pending in apps:
            self.web_app_open_requested.emit(pending, apps[pending], comfy_port)
        elif pending is not None:
            self.set_status(self._tr("Подприложение уже остановлено."))

    # -- режим запуска ----------------------------------------------------

    def _fill_mode_combo(self, current):
        self.mode_combo.blockSignals(True)
        self.mode_combo.clear()
        for value, label in MODES:
            self.mode_combo.addItem(self._tr(label), value)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(current)))
        self.mode_combo.blockSignals(False)

    def selected_mode(self) -> str:
        return normalize_mode(self.mode_combo.currentData())

    def _on_mode_changed(self, _index):
        mode = self.selected_mode()
        # Сохраняется сразу (как поля настроек), а не только при запуске:
        # выбор должен пережить перезапуск Studio.
        self.config.update({"interface": mode})
        self._refresh_launch_btn()
        self.mode_changed.emit(mode)

    def _refresh_launch_btn(self):
        mode = self.selected_mode()
        comfy_mode = is_comfy_family(mode)
        busy = self._comfy_launching or self._rvc_busy or (
            is_lm_studio_mode(mode) and self._lm_studio_busy
        )
        root_path = self.config.get("root_path") or ""
        if self._invalid_comfy_root is not None and (not comfy_mode or self._invalid_comfy_root != root_path):
            self._invalid_comfy_root = None
            self.status_label.clear()
        has_folder_error = self._invalid_comfy_root is not None
        needs_folder = (
            comfy_mode
            and (not root_path.strip() or has_folder_error)
            and not self._comfy_busy
            and self._shared_comfy_port is None
        )
        picker_layout = self._notice_layout if has_folder_error else self._sections["launch"]
        if picker_layout.indexOf(self.choose_comfy_root_btn) == -1:
            picker_layout.addWidget(self.choose_comfy_root_btn, alignment=Qt.AlignLeft)
        self.choose_comfy_root_btn.setVisible(needs_folder)
        self.choose_comfy_root_btn.setEnabled(not busy)
        self.launch_btn.setVisible(not needs_folder)
        self.launch_btn.setEnabled(not busy)

    def _choose_comfy_root(self):
        root_path = QFileDialog.getExistingDirectory(self, self.choose_comfy_root_btn.text())
        if not root_path:
            return
        ok, message = validate_portable_root(root_path)
        if not ok:
            self._show_comfy_root_error(message)
            return
        self.settings_dialog.comfyui_page.set_root_path(root_path)
        self.settings_dialog.flush()
        self.set_status("")

    def _show_comfy_root_error(self, message):
        self._invalid_comfy_root = self.config.get("root_path") or ""
        self.status_label.setText(self._tr(message))
        log.warning("Проверка папки не пройдена: %s", message)
        self._refresh_launch_btn()

    def set_lm_studio_state(self, state, message=""):
        self._lm_studio_busy = state in ("starting", "running", "failed_active")
        # Keep Stop available after an OS failure to terminate the process.
        self.lm_studio_running_bar.setVisible(self._lm_studio_busy or state == "failed_active")
        self.lm_studio_open_btn.setEnabled(state == "running")
        self.lm_studio_running_label.setText(message)
        self._refresh_launch_btn()
        if state == "failed":
            self.set_status(message)

    # -- состояние "сервер уже запущен" --------------------------------

    def _open_settings_dialog(self):
        """Открывает единое дерево настроек НЕмодально (show()/raise(),
        а не exec()) -- это правка по замечанию пользователя: exec()
        делает диалог application-modal, из-за чего окно PromptVault,
        открытое кнопкой "Open PromptVault settings..." внутри этого же
        диалога (см. ui/settings/promptvault_page.py), оказывалось
        заблокировано и визуально пряталось ЗА модальным диалогом
        настроек лаунчера -- взаимодействовать с ним можно было, только
        закрыв диалог настроек. Немодальное окно ведёт себя так же, как
        и собственное окно настроек PromptVault (тоже show()/raise(),
        не exec()) -- оба могут быть открыты одновременно."""
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def set_server_running(self, running: bool, port=None):
        self.running_bar.setVisible(running)
        if running and port:
            self.running_label.setText(f"ComfyUI уже запущен на порту {port}")
        self._comfy_busy = running
        self._refresh_launch_btn()
        self.settings_dialog.set_running_state(running, port)

    def set_rvc_running(self, running: bool, port=None, mode=None):
        """Полоса «Ultimate RVC запущен» (зелёная, с Открыть/Остановить)."""
        self.rvc_running_bar.setVisible(running)
        if running:
            name = mode_label(mode) if mode else "Ultimate RVC"
            text = self._tr("{} запущен на порту {}").format(name, port)
            self.rvc_running_label.setText(text)

    def show_rvc_progress(self, text):
        self.progress_status_label.setText(text)
        self.progress_row.setVisible(True)
        self._configure_dashboard_motion()
        self._rvc_busy = True
        self._refresh_launch_btn()

    def update_rvc_progress(self, text):
        self.progress_status_label.setText(text)

    def hide_rvc_progress(self):
        # Полоса прогресса общая с запуском ComfyUI -- не прячем её, если
        # ComfyUI в этот момент как раз запускается.
        if not self._comfy_launching:
            self.progress_row.setVisible(False)
            self._configure_dashboard_motion()
        self._rvc_busy = False
        self._refresh_launch_btn()

    # -- Remote (этап 1 дорожной карты): ретрансляция вниз, к
    # AppSettingsDialog/RemoteSettingsPage -- см. remote_enable_toggled и
    # соседние сигналы выше -----------------------------------------------

    def set_remote_running_state(self, running: bool, error: str | None = None) -> None:
        self.settings_dialog.set_remote_running_state(running, error)

    def show_lan_url(self, url: str | None) -> None:
        self.settings_dialog.show_lan_url(url)

    def show_remote_pairing_code(self, code: str, expires_at_text: str, attempts_left: int) -> None:
        self.settings_dialog.show_remote_pairing_code(code, expires_at_text, attempts_left)

    def show_remote_pairing_error(self, message: str) -> None:
        self.settings_dialog.show_remote_pairing_error(message)

    def set_remote_devices(self, devices: list) -> None:
        self.settings_dialog.set_remote_devices(devices)

    def set_remote_ssh_busy(self, busy: bool) -> None:
        self.settings_dialog.set_remote_ssh_busy(busy)

    def choose_remote_ssh_host(self, candidates: list) -> str | None:
        return self.settings_dialog.choose_remote_ssh_host(candidates)

    def show_remote_ssh_result(self, host: str, key_version: int, warnings: list) -> None:
        self.settings_dialog.show_remote_ssh_result(host, key_version, warnings)

    def show_remote_ssh_error(self, message: str) -> None:
        self.settings_dialog.show_remote_ssh_error(message)

    def show_remote_devices_error(self, message: str) -> None:
        self.settings_dialog.show_remote_devices_error(message)

    # -- прогресс запуска (вместо отдельной страницы) --------------------

    def show_launch_progress(self, text):
        self.progress_status_label.setText(text)
        self.progress_row.setVisible(True)
        self._configure_dashboard_motion()
        self._comfy_launching = True
        self._set_launch_controls_enabled(False)

    def update_launch_progress(self, text):
        self.progress_status_label.setText(text)

    def hide_launch_progress(self):
        self._comfy_launching = False
        if not self._rvc_busy:
            self.progress_row.setVisible(False)
            self._configure_dashboard_motion()
        self._set_launch_controls_enabled(True)

    def _set_launch_controls_enabled(self, enabled):
        self._comfy_busy = not enabled
        self._refresh_launch_btn()
        self.settings_dialog.set_running_state(not enabled)

    # -- прочее ------------------------------------------------------

    def set_status(self, text):
        self.status_label.setText(text)
        if self._invalid_comfy_root is not None:
            self._invalid_comfy_root = None
            self._refresh_launch_btn()

    def _tr(self, text):
        return self.loc.tr(text) if self.loc is not None else text

    def retranslate_ui(self):
        """Перевыставляет уже построенные тексты этой страницы (и её
        LogPanel/AppSettingsDialog) после смены языка — сам по себе выбор
        языка не обновляет текст уже созданных виджетов."""
        self.running_label.setText(self._tr("ComfyUI уже запущен"))
        self.stop_running_btn.setText(self._tr("Остановить ComfyUI"))
        self.settings_btn.setText(self._tr("Настройки..."))
        self.settings_dialog.retranslate_ui()
        self.tools_box.setTitle(self._tr("Другие инструменты"))
        for btn in self.external_launch_btns.values():
            btn.setText(self._tr("Запустить"))
        self.launch_btn.setText(self._tr("Запустить"))
        self.choose_comfy_root_btn.setText(self._tr("Выбрать папку ComfyUI Portable"))
        self.rvc_open_btn.setText(self._tr("Открыть"))
        self.rvc_stop_btn.setText(self._tr("Остановить"))
        self.lm_studio_open_btn.setText(self._tr("Открыть"))
        self.lm_studio_stop_btn.setText(self._tr("Остановить"))
        self.web_apps_label.setText(self._tr("Запущенные подприложения"))
        self.web_apps_combo.setAccessibleName(self.web_apps_label.text())
        self.web_apps_open_btn.setText(self._tr("Открыть"))
        self._fill_mode_combo(self.selected_mode())
        self.cancel_launch_btn.setText(self._tr("Отмена"))
        self._refresh_external_status()
        self.log_panel.retranslate_ui()
        self.resource_bar.retranslate_ui()
        self.dashboard.retranslate_ui()

    def _refresh_external_status(self):
        """Показывает, готово ли каждое приложение к запуску (и как именно
        оно будет запущено) — чисто информационно, путь не редактируется."""
        for app in EXTERNAL_APPS:
            status_label = self.external_status_labels[app.subdir]
            if app.subdir in IN_PROCESS_WINDOW_FACTORIES:
                # Монолитная сборка ComfyUIStudio: инструмент открывается
                # окном этого же процесса, отдельный exe/подпроцесс не
                # ищется и не нужен.
                status_label.setText(self._tr("Готово — откроется в этом же приложении."))
                status_label.setStyleSheet("color: #6fbf73;")
                continue
            cmd, cwd, error = resolve_external_launch(app)
            if error:
                status_label.setText(error)
                status_label.setStyleSheet("color: #d9534f;")
            else:
                status_label.setText(self._tr("Найдено: {}").format(cwd))
                status_label.setStyleSheet("color: #6fbf73;")

    def _launch_external(self, app: "ExternalApp"):
        status_label = self.external_status_labels[app.subdir]

        factory = IN_PROCESS_WINDOW_FACTORIES.get(app.subdir)
        if factory is not None:
            self._open_in_process_window(app, factory, status_label)
            return

        ok, message = launch_external_app(app)
        if ok:
            status_label.setText(
                self._tr("{} запущен в отдельном процессе.").format(app.label)
            )
            status_label.setStyleSheet("color: #6fbf73;")
        else:
            status_label.setText(message)
            status_label.setStyleSheet("color: #d9534f;")

    def _open_in_process_window(self, app: "ExternalApp", factory, status_label):
        """Открывает окно инструмента комплекта в текущем процессе (см.
        IN_PROCESS_WINDOW_FACTORIES/register_in_process_app выше). Если
        окно уже было открыто и просто свёрнуто/скрыто за другими окнами —
        поднимает существующее вместо создания второго.

        Когда пользователь ЗАКРЫВАЕТ окно (крестиком), оно не просто
        прячется: WA_DeleteOnClose заставляет Qt реально уничтожить его
        C++-объект после closeEvent, сигнал destroyed чистит запись в
        self._child_windows, а gc.collect() сразу забирает то, что окно
        держало в памяти. Отдельно от самого окна доступен и общий
        механизм ON_CLOSE_CALLBACKS/register_in_process_app (см.
        _on_child_window_destroyed ниже) -- для освобождения того, что
        окну не принадлежит, но переживает его уничтожение (module-level
        кеши инструмента); сейчас ни один зарегистрированный инструмент
        такой callback не использует.
        """
        window = self._child_windows.get(app.subdir)
        if window is None:
            from comfyui_studio.mem_diagnostics import log_memory
            log_memory(f"до открытия окна '{app.subdir}'")
            try:
                window = factory()
            except Exception as e:
                log.exception("Не удалось открыть окно %s", app.label)
                if status_label is not None:
                    status_label.setText(f"Не удалось открыть {app.label}: {e}")
                    status_label.setStyleSheet("color: #d9534f;")
                return
            log_memory(f"после factory() окна '{app.subdir}' (окно построено, ещё не показано)")
            window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
            window.destroyed.connect(
                lambda _obj=None, subdir=app.subdir: self._on_child_window_destroyed(subdir)
            )
            self._child_windows[app.subdir] = window

        window.show()
        window.raise_()
        window.activateWindow()

        if status_label is not None:
            status_label.setText(self._tr("{} открыт.").format(app.label))
            status_label.setStyleSheet("color: #6fbf73;")
        return window

    def import_promptvault_result(self, path):
        app = next(app for app in EXTERNAL_APPS if app.subdir == "promptvault")
        factory = IN_PROCESS_WINDOW_FACTORIES.get(app.subdir)
        if factory is None:
            return False
        window = self._open_in_process_window(app, factory, self.external_status_labels.get(app.subdir))
        if window is None or not window.gallery.add_dropped_files([str(path)]):
            return False
        return window.open_import_folder(path.parent)

    def _on_child_window_destroyed(self, subdir):
        from comfyui_studio.mem_diagnostics import log_memory

        self._child_windows.pop(subdir, None)
        log_memory(f"окно '{subdir}' уничтожено (Qt-объект), до on_close callback")

        # module-level кеши инструмента не принадлежат самому Qt-окну и
        # не освобождаются его уничтожением -- см.
        # ON_CLOSE_CALLBACKS/register_in_process_app в tool_registry.py
        # (сейчас ни один зарегистрированный инструмент такой callback
        # не использует). Вызываем ДО gc.collect() ниже, чтобы то, что
        # этот callback дереференсит, успело попасть под сборку мусора
        # в этом же проходе.
        on_close = ON_CLOSE_CALLBACKS.get(subdir)
        if on_close is not None:
            try:
                on_close()
            except Exception:
                log.exception(
                    "on_close callback инструмента '%s' упал", subdir
                )
            log_memory(f"после on_close callback для '{subdir}'")

        # Явный gc.collect() — на объекте окна почти наверняка были
        # цикличные ссылки (сигналы/слоты, родитель/потомок в Qt), которые
        # обычный refcounting сам по себе не всегда убирает сразу же.
        gc.collect()
        log_memory(f"после gc.collect() (закрытие '{subdir}', итог)")
        log.info(
            "Окно инструмента '%s' закрыто и удалено из памяти процесса",
            subdir,
        )

    def _on_launch(self):
        # Правки, сделанные меньше AUTOSAVE_DEBOUNCE_MS назад (например,
        # путь вписан и сразу нажато «Запустить»), ещё не в хранилище —
        # сначала сохраняем их, затем берём снимок на момент запуска.
        self.settings_dialog.flush()
        mode = self.selected_mode()
        if mode == LM_STUDIO:
            self.set_status("")
            self.lm_studio_launch_requested.emit()
            return
        if mode == LM_STUDIO_APP:
            self.set_status("")
            self.lm_studio_app_launch_requested.emit()
            return
        if is_rvc_mode(mode):
            # Ultimate RVC не зависит от ComfyUI: папка/скрипт ComfyUI тут
            # не проверяются, запуск ведёт MainWindow через RvcController.
            self.set_status("")
            self.log_panel.text.clear()
            self.rvc_launch_requested.emit(mode)
            return
        cfg = self.config.cfg
        if self._comfy_busy or active_port(COMFYUI) is not None:
            self.set_status("")
            self.launch_requested.emit(cfg)
            return
        root_path = cfg.get("root_path", "")
        ok, msg = validate_portable_root(root_path)
        if not ok:
            self._show_comfy_root_error(msg)
            return
        script = cfg.get("script", "")
        if not script:
            self.set_status(self._tr("Выберите скрипт запуска"))
            return

        self.set_status("")
        self.log_panel.text.clear()
        self.config.save()
        self.launch_requested.emit(cfg)
