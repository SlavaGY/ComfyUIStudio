"""ComfyUI queue window that follows the desktop resource monitor."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..core.launch_mode import mode_label
from ..core.queue_snapshot import QueueSnapshot
from ..core.system_monitor_formatters import format_eta_seconds

_STATES = {
    "running": "Выполняется",
    "pending": "Ожидает",
    "done": "Готово",
    "error": "Ошибка",
    "cancelled": "Отменено",
    "unknown": "Неизвестный статус",
}


class QueuePanel(QDialog):
    open_job = Signal(str, str, int)
    cancel_job = Signal(str, str, int)

    def __init__(self, translate, parent=None):
        super().__init__(parent)
        self.tr_text = translate
        self._snapshot = QueueSnapshot()
        self.resize(790, 390)
        layout = QVBoxLayout(self)
        self.connection = QLabel()
        layout.addWidget(self.connection)
        self.table = QTableWidget(0, 6)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.itemSelectionChanged.connect(self._sync_actions)
        self.table.itemDoubleClicked.connect(lambda _item: self._emit_action(self.open_job))
        layout.addWidget(self.table)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.open_button = QPushButton()
        self.cancel_button = QPushButton()
        self.close_button = QPushButton()
        self.open_button.clicked.connect(lambda: self._emit_action(self.open_job))
        self.cancel_button.clicked.connect(lambda: self._emit_action(self.cancel_job))
        self.close_button.clicked.connect(self.hide)
        row.addWidget(self.open_button)
        row.addWidget(self.cancel_button)
        row.addStretch()
        row.addWidget(self.close_button)
        self._busy = False
        self.retranslate()

    def retranslate(self):
        tr = self.tr_text
        self.setWindowTitle(tr("Очередь ComfyUI"))
        self.table.setHorizontalHeaderLabels([
            tr("Источник"), tr("Состояние"), tr("Позиция"), tr("Прогресс"),
            tr("Оценка времени"), tr("ID задания"),
        ])
        self.open_button.setText(tr("Открыть задание"))
        self.cancel_button.setText(tr("Убрать из очереди"))
        self.close_button.setText(tr("Закрыть"))
        self.update_snapshot(self._snapshot)

    def selected_job(self):
        row = self.table.currentRow()
        return self._snapshot.items[row] if 0 <= row < len(self._snapshot.items) else None

    def set_busy(self, busy):
        self._busy = busy
        self._sync_actions()

    def set_error(self, message):
        self.error.setText(self.tr_text(message) if message else "")
        self.error.setVisible(bool(message))

    def _emit_action(self, action):
        job = self.selected_job()
        if not job or not job.source or self._snapshot.port is None:
            return
        if action == self.cancel_job and not self.cancel_button.isEnabled():
            return
        self.set_error("")
        action.emit(job.source, job.prompt_id, self._snapshot.port)

    def _sync_actions(self):
        job = self.selected_job()
        owned = bool(job and job.source)
        self.open_button.setEnabled(owned)
        self.cancel_button.setText(self.tr_text(
            "Отменить задание" if job and job.state == "running" else "Убрать из очереди"
        ))
        can_cancel = bool(job and self._snapshot.can_cancel(job))
        self.cancel_button.setVisible(can_cancel)
        self.cancel_button.setEnabled(can_cancel and not self._busy)

    def update_snapshot(self, snapshot):
        selected = self.selected_job()
        self._snapshot = snapshot
        tr = self.tr_text
        if snapshot.connected:
            message = tr("Заданий в очереди нет.") if not snapshot.items else ""
        elif snapshot.last_updated is not None:
            message = tr("Связь с ComfyUI прервана. Последнее обновление в {}.").format(
                snapshot.last_updated.strftime("%H:%M:%S")
            )
        else:
            message = tr("Нет связи с ComfyUI.")
        self.connection.setText(message)
        self.connection.setVisible(bool(message))
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(snapshot.items))
        current_row = -1
        for row, job in enumerate(snapshot.items):
            progress = "{}/{}".format(*job.progress) if job.progress else "—"
            columns = (
                mode_label(job.source) if job.source else tr("Источник неизвестен"),
                tr(_STATES[job.state]),
                str(job.position) if job.position is not None else "—",
                progress,
                format_eta_seconds(job.eta_seconds) if job.eta_seconds is not None else "—",
                job.prompt_id,
            )
            for col, value in enumerate(columns):
                cell = self.table.item(row, col)
                if cell is None:
                    cell = QTableWidgetItem()
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
                    self.table.setItem(row, col, cell)
                cell.setText(value)
            if selected and selected.prompt_id == job.prompt_id:
                current_row = row
        self.table.setCurrentCell(current_row, 0)
        self.table.setUpdatesEnabled(True)
        self.table.blockSignals(False)
        self._sync_actions()
