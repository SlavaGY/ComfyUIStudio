"""Independent diagnostic checks and a report composed from safe result fields."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...core.background import BackgroundTask
from ...core.config_store import ConfigStore
from ...core.diagnostics import (
    TOOL_WORKFLOWS,
    DiagnosticProbe,
    DiagnosticResult,
    build_diagnostic_probes,
)
from ...core.launch_mode import IEDITOR, mode_label


@dataclass
class _Row:
    component: QLabel
    state: QLabel
    reason: QLabel
    retry: QPushButton
    action: QPushButton
    task: BackgroundTask
    timer: QTimer
    probe: DiagnosticProbe
    queued: DiagnosticProbe | None = None
    result: DiagnosticResult | None = None


class DiagnosticsSettingsPage(QWidget):
    settings_requested = Signal()
    refresh_requested = Signal()

    def __init__(self, config: ConfigStore, initial_mode, loc=None, parent=None, *, spawn=None) -> None:
        super().__init__(parent)
        self._config = config
        self.loc = loc
        self._spawn = spawn
        self._rows: dict[str, _Row] = {}
        self._comfy_port: int | None = None

        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.tool_label = QLabel()
        self.tool_combo = QComboBox()
        self.tool_label.setBuddy(self.tool_combo)
        for mode in TOOL_WORKFLOWS:
            self.tool_combo.addItem(mode_label(mode), mode)
        self.tool_combo.setCurrentIndex(self.tool_combo.findData(initial_mode if initial_mode in TOOL_WORKFLOWS else IEDITOR))
        self.refresh_btn = QPushButton()
        self.copy_btn = QPushButton()
        self.copy_btn.setEnabled(False)
        controls.addWidget(self.tool_label)
        controls.addWidget(self.tool_combo)
        controls.addStretch()
        layout.addLayout(controls)
        actions = QHBoxLayout()
        actions.addWidget(self.refresh_btn)
        actions.addWidget(self.copy_btn)
        actions.addStretch()
        layout.addLayout(actions)

        self.grid = QGridLayout()
        self.grid.setColumnStretch(2, 1)
        self.headers = [QLabel() for _ in range(4)]
        for column, header in enumerate(self.headers):
            self.grid.addWidget(header, 0, column)
        layout.addLayout(self.grid)
        layout.addStretch()
        self.refresh_btn.clicked.connect(self.refresh)
        self.copy_btn.clicked.connect(self.copy_report)
        self.tool_combo.currentIndexChanged.connect(self.refresh)
        self.retranslate_ui()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._rows:
            self.refresh()

    def set_comfy_port(self, port: int | None):
        if self._comfy_port != port:
            self._comfy_port = port
            if self.isVisible():
                self.refresh()

    def _tr(self, value):
        return self.loc.tr(value) if self.loc else value

    def _add_row(self, probe: DiagnosticProbe) -> _Row:
        component, state, reason = QLabel(), QLabel(), QLabel()
        reason.setTextFormat(Qt.TextFormat.PlainText)
        for label in (component, state, reason):
            label.setWordWrap(True)
        actions = QVBoxLayout()
        retry, action = QPushButton(), QPushButton()
        actions.addWidget(retry)
        actions.addWidget(action)
        position = len(self._rows) + 1
        self.grid.addWidget(component, position, 0)
        self.grid.addWidget(state, position, 1)
        self.grid.addWidget(reason, position, 2)
        self.grid.addLayout(actions, position, 3)
        row = _Row(component, state, reason, retry, action, BackgroundTask(self, spawn=self._spawn), QTimer(self, singleShot=True), probe)
        retry.clicked.connect(lambda: self._retry(probe.key))
        action.clicked.connect(lambda: self._open_action(row))
        row.timer.timeout.connect(lambda: self._timed_out(row))
        self._rows[probe.key] = row
        return row

    def refresh(self):
        self.refresh_requested.emit()
        for probe in build_diagnostic_probes(self._config.cfg, self.tool_combo.currentData(), self._comfy_port):
            row = self._rows.get(probe.key) or self._add_row(probe)
            if row.task.is_busy():
                row.queued = probe
            else:
                self._start(row, probe)

    def _retry(self, key: str):
        self.refresh_requested.emit()
        for probe in build_diagnostic_probes(self._config.cfg, self.tool_combo.currentData(), self._comfy_port):
            if probe.key == key:
                self._start(self._rows[key], probe)
                break

    def _start(self, row: _Row, probe: DiagnosticProbe):
        row.probe = probe
        row.result = None
        row.timer.start(probe.timeout_ms)
        row.task.run(probe.run, lambda result, error: self._finished(row, result, error))
        self._render_row(row)

    def _timed_out(self, row: _Row):
        row.result = DiagnosticResult("Таймаут", "Проверка превысила допустимое время.")
        self._render_row(row)

    def _finished(self, row: _Row, result: DiagnosticResult | None, error: Exception | None):
        row.timer.stop()
        if row.queued is not None:
            pending, row.queued = row.queued, None
            self._start(row, pending)
            return
        if row.result is None:
            row.result = result if error is None and result is not None else DiagnosticResult("Требует внимания", "Не удалось завершить проверку.")
        self._render_row(row)

    def _reason(self, result: DiagnosticResult) -> str:
        details = result.details
        if result.action == "models":
            details = (", ".join(self._tr(str(model)) for model in details),)
        return self._tr(result.reason).format(*details)

    def _render_row(self, row: _Row):
        result = row.result
        row.component.setText(self._tr(row.probe.component))
        row.state.setText(self._tr(result.state if result else "Проверка…"))
        row.reason.setText(self._reason(result) if result else "")
        row.retry.setText(self._tr("Проверить снова"))
        row.retry.setEnabled(not row.task.is_busy())
        action = result.action if result else None
        row.action.setVisible(action is not None)
        row.action.setText(self._tr("Открыть папку моделей" if action == "models" else "Настройки ComfyUI"))
        self.copy_btn.setEnabled(any(item.result is not None for item in self._rows.values()))

    def _open_action(self, row: _Row):
        if row.result is None:
            return
        if row.result.action == "settings":
            self.settings_requested.emit()
        elif row.result.action == "models":
            root = self._config.cfg.get("root_path")
            path = Path(root) / "ComfyUI" / "models" if root else None
            if path is None or not path.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                QMessageBox.information(self, self._tr("Диагностика"), self._tr("Папка моделей недоступна."))

    def report(self) -> str:
        lines = [self._tr("Диагностика ComfyUI Studio")]
        for row in self._rows.values():
            if row.result:
                lines.append(" · ".join((self._tr(row.probe.component), self._tr(row.result.state), self._reason(row.result))))
        return "\n".join(lines)

    def copy_report(self):
        QGuiApplication.clipboard().setText(self.report())

    def retranslate_ui(self):
        self.tool_label.setText(self._tr("Инструмент"))
        self.refresh_btn.setText(self._tr("Проверить всё"))
        self.copy_btn.setText(self._tr("Копировать отчёт"))
        for label, title in zip(self.headers, ("Компонент", "Состояние", "Причина", "Действие")):
            label.setText(self._tr(title))
        for row in self._rows.values():
            self._render_row(row)
