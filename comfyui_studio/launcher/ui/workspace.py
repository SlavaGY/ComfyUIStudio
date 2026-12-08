"""Keep open tools in one desktop session."""

from dataclasses import dataclass

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.launch_mode import IEDITOR, mode_label
from .browser_page import BrowserPage


@dataclass
class ToolTab:
    widget: QWidget
    button: QPushButton
    location: int
    instance_id: object


class Workspace(QWidget):
    launcher_requested = Signal()
    queue_requested = Signal()
    stop_comfy_requested = Signal()

    def __init__(self, launcher, create_page, loc=None, parent=None):
        super().__init__(parent)
        self._launcher = launcher
        self._create_page = create_page
        self._loc = loc
        self._tabs: dict[str, ToolTab] = {}
        self._active_mode = None
        self._closing_modes: set[str] = set()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        navbar = QWidget(self)
        navbar.setStyleSheet("""
            QPushButton#workspaceNavigation:checked {
                font-weight: bold;
                border-bottom: 2px solid palette(highlight);
            }
        """)
        row = QHBoxLayout(navbar)
        row.setContentsMargins(10, 5, 10, 5)
        row.setSpacing(6)
        layout.addWidget(navbar)

        self._navigation = QButtonGroup(self)
        self._home_button = QPushButton()
        self._home_button.setObjectName("workspaceNavigation")
        self._home_button.setCheckable(True)
        self._home_button.clicked.connect(self.launcher_requested.emit)
        self._navigation.addButton(self._home_button)
        row.addWidget(self._home_button)
        self._tab_row = QHBoxLayout()
        self._tab_row.setSpacing(6)
        row.addLayout(self._tab_row)
        row.addStretch(1)

        self._queue_button = QPushButton()
        self._queue_button.clicked.connect(self.queue_requested.emit)
        row.addWidget(self._queue_button)
        self._close_button = QPushButton()
        self._close_button.clicked.connect(self._close_current_view)
        row.addWidget(self._close_button)
        self._stop_button = QPushButton()
        self._stop_button.clicked.connect(self.stop_comfy_requested.emit)
        row.addWidget(self._stop_button)
        self.set_comfy_running(False)

        self.stack = QStackedWidget(self)
        self.stack.addWidget(launcher)
        self.stack.currentChanged.connect(self._update_active_view)
        layout.addWidget(self.stack, 1)
        self._update_active_view()
        self.retranslate_ui()

    def _tr(self, text):
        return self._loc.tr(text) if self._loc is not None else text

    def page(self, mode):
        tab = self._tabs.get(mode)
        return tab.widget if tab is not None else None

    def modes(self):
        return tuple(self._tabs)

    def instance_id(self, mode):
        return self._tabs[mode].instance_id

    def set_comfy_running(self, running):
        self._stop_button.setEnabled(running)

    def open(self, mode, location, instance_id, *, activate=True):
        tab = self._tabs.get(mode)
        if tab is None:
            page = self._create_page(mode)
            button = QPushButton(self._tr(mode_label(mode)))
            button.setObjectName("workspaceNavigation")
            button.setCheckable(True)
            button.clicked.connect(lambda: self.activate(mode))
            self._navigation.addButton(button)
            self._tab_row.addWidget(button)
            self.stack.addWidget(page)
            tab = ToolTab(page, button, location, instance_id)
            self._tabs[mode] = tab
            reload = True
        else:
            reload = tab.location != location or tab.instance_id != instance_id
            reload |= isinstance(tab.widget, BrowserPage) and tab.widget.needs_reload()
            tab.location, tab.instance_id = location, instance_id

        if reload:
            if isinstance(tab.widget, BrowserPage):
                tab.widget.load(location, allow_downloads=mode == IEDITOR)
            else:
                tab.widget.load(location)
        if activate:
            self.activate(mode)
        return tab.widget

    def refresh(self, mode, location, instance_id):
        tab = self._tabs[mode]
        if tab.location != location or tab.instance_id != instance_id:
            self.open(mode, location, instance_id, activate=False)

    def activate(self, mode):
        tab = self._tabs.get(mode)
        if tab is not None:
            if isinstance(tab.widget, BrowserPage) and tab.widget.needs_reload():
                tab.widget.load(tab.location, allow_downloads=mode == IEDITOR)
            self.stack.setCurrentWidget(tab.widget)

    def show_launcher(self):
        self.stack.setCurrentWidget(self._launcher)

    def flush_ieditor_draft(self, on_done):
        page = self.page(IEDITOR)
        if page is None:
            on_done(True)
        else:
            page.flush_ieditor_draft(on_done)

    def close_view(self, mode):
        page = self.page(mode)
        if page is None or mode in self._closing_modes:
            return
        if mode == IEDITOR:
            self._closing_modes.add(mode)
            self._close_button.setEnabled(False)
            page.flush_ieditor_draft(lambda saved: self._after_draft_flush(page, saved))
        else:
            self.drop(mode)

    def warn_draft_unsaved(self):
        QMessageBox.warning(
            self, self._tr("IEditor"),
            self._tr("Не удалось сохранить черновик IEditor. Повторите сохранение перед закрытием."),
        )

    def _after_draft_flush(self, page, saved):
        if self.page(IEDITOR) is page:
            self._closing_modes.discard(IEDITOR)
            if saved:
                self.drop(IEDITOR)
            else:
                self.warn_draft_unsaved()
        self._close_button.setEnabled(self._active_mode is not None and self._active_mode not in self._closing_modes)

    def drop(self, mode):
        tab = self._tabs.pop(mode, None)
        if tab is None:
            return
        self._closing_modes.discard(mode)
        if self.stack.currentWidget() is tab.widget:
            self.show_launcher()
        tab.widget.unload()
        self.stack.removeWidget(tab.widget)
        tab.widget.deleteLater()
        self._navigation.removeButton(tab.button)
        self._tab_row.removeWidget(tab.button)
        tab.button.deleteLater()

    def close_all(self):
        for mode in self.modes():
            self.drop(mode)

    def _close_current_view(self):
        if self._active_mode is not None:
            self.close_view(self._active_mode)

    def _update_active_view(self, _index=None):
        page = self.stack.currentWidget()
        before = self._active_mode
        self._active_mode = next((mode for mode, tab in self._tabs.items() if tab.widget is page), None)
        if before == IEDITOR and self._active_mode != IEDITOR:
            editor = self.page(IEDITOR)
            if editor is not None:
                editor.flush_ieditor_draft()
        for mode, tab in self._tabs.items():
            if isinstance(tab.widget, BrowserPage):
                tab.widget.set_workspace_visibility(mode == self._active_mode and self.isVisible())
        highlighted = self._tabs[self._active_mode].button if self._active_mode is not None else self._home_button
        highlighted.setChecked(True)
        self._close_button.setEnabled(self._active_mode is not None and self._active_mode not in self._closing_modes)

    def retranslate_ui(self):
        self._home_button.setText(self._tr("В лаунчер"))
        self._queue_button.setText(self._tr("Очередь"))
        self._close_button.setText(self._tr("Закрыть вкладку"))
        self._stop_button.setText(self._tr("Остановить ComfyUI"))
        for mode, tab in self._tabs.items():
            tab.button.setText(self._tr(mode_label(mode)))
            tab.widget.retranslate_ui()
