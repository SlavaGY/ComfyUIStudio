"""Storage totals, searchable entries and reversible actions in Studio settings."""

from __future__ import annotations

import logging

from PySide6.QtCore import QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...core import storage

_CATEGORIES = (
    ("history", "История IEditor"),
    ("sources", "Исходники IEditor"),
    ("outputs", "Результаты IEditor"),
    ("cache", "Кэш миниатюр PromptVault"),
)
_REASONS = {
    "active": "Используется активным заданием или черновиком",
    "shared": "Используется несколькими записями",
    "unmanaged": "Файл вне истории IEditor",
    "unavailable": "Хранилище недоступно",
    "not_found": "Запись не найдена",
    "changed": "Файл изменился после проверки",
}
_RESULT_LIMIT = 500
log = logging.getLogger(__name__)


def _size(bytes_count: int) -> str:
    value = float(bytes_count)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return str(bytes_count)


class StorageSettingsPage(QWidget):
    completed = Signal(str, object)

    def __init__(self, config, loc=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.loc = loc
        self._data: storage.StorageInventory | None = None
        self._busy = False
        self._rows = []
        self._retry = None
        self._report = None
        self.completed.connect(self._receive)

        root = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        root.addWidget(self.summary)
        filters = QHBoxLayout()
        self.category = QComboBox()
        for key, title in _CATEGORIES:
            self.category.addItem(title, key)
        filters.addWidget(self.category)
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        root.addLayout(filters)
        self.category.currentIndexChanged.connect(self._render)
        self.search.textChanged.connect(self._render)

        self.table = QTableWidget(0, 3)
        self.table.setMinimumHeight(190)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)
        self.table.itemSelectionChanged.connect(self._buttons)

        folders = QHBoxLayout()
        self.open_btn = QPushButton()
        self.open_btn.clicked.connect(self._open_folder)
        folders.addWidget(self.open_btn)
        self.output_btn = QPushButton()
        self.output_btn.clicked.connect(self._choose_output)
        folders.addWidget(self.output_btn)
        self.refresh_btn = QPushButton()
        self.refresh_btn.clicked.connect(self.refresh)
        folders.addWidget(self.refresh_btn)
        root.addLayout(folders)

        actions = QHBoxLayout()
        self.remove_btn = QPushButton()
        self.remove_btn.clicked.connect(self._remove)
        actions.addWidget(self.remove_btn)
        self.restore_btn = QPushButton()
        self.restore_btn.clicked.connect(lambda: self._metadata(True))
        actions.addWidget(self.restore_btn)
        self.retry_btn = QPushButton()
        self.retry_btn.clicked.connect(self._retry_failed)
        actions.addWidget(self.retry_btn)
        root.addLayout(actions)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setObjectName("mutedLabel")
        root.addWidget(self.status)
        self.retranslate_ui()

    def tr(self, text):
        return self.loc.tr(text) if self.loc else text

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def _run(self, task, action):
        if self._busy:
            return
        self._busy = True
        self.status.setText(self.tr("Проверка хранилища…"))
        self._buttons()

        def run():
            try:
                result = task()
            except (OSError, ValueError):
                log.exception("Could not complete storage maintenance")
                result = None
            self.completed.emit(action, result)

        QThreadPool.globalInstance().start(run)

    def refresh(self):
        config = self.config.cfg
        self._run(lambda: storage.scan_storage(storage.storage_roots(config)), "scan")

    def _receive(self, action, result):
        self._busy = False
        if result is None:
            self.status.setText(self.tr("Хранилище недоступно"))
            self._buttons()
            return
        if action == "scan":
            self._data = result
            self._render()
            return
        self._retry, self._report = result
        if self._report:
            report = QMessageBox(self)
            report.setIcon(QMessageBox.Icon.Warning)
            report.setWindowTitle(self.tr("Операции с хранилищем"))
            report.setText(self.tr("Некоторые операции не завершены."))
            report.setDetailedText("\n".join(f"{item} — {self.tr(_REASONS.get(code, code))}" for item, code in self._report))
            report.exec()
        self.refresh()

    def _render(self):
        category = self.category.currentData()
        data = self._data
        self._rows = []
        if data:
            self.summary.setText(" · ".join(f"{self.tr(label)} {_size(data.size(key))}" for key, label in _CATEGORIES))
            needle = self.search.text().strip().casefold()
            if category == "history":
                self._rows = [
                    (row.get("prompt") or row["prompt_id"], "—",
                     "Удалено" if row.get("deleted_at") is not None else "Завершено" if row.get("result") else "В работе",
                     row)
                    for row in data.jobs
                    if not needle or needle in f"{row.get('prompt', '')} {row['prompt_id']}".casefold()
                ]
            else:
                self._rows = [
                    (str(item.path), _size(item.size), _REASONS.get(item.blocker, ""), item)
                    for item in data.files
                    if item.category == category and needle in str(item.path).casefold()
                ]
        self.table.setRowCount(min(len(self._rows), _RESULT_LIMIT))
        for index, (name, size, state, _) in enumerate(self._rows[:_RESULT_LIMIT]):
            for col, value in enumerate((name, size, self.tr(state) if state else "")):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(str(value))
                self.table.setItem(index, col, cell)
        self.status.setText(self._status_message())
        self._buttons()

    def _status_message(self):
        if self._data and (self._data.history_status != "ok" or self._data.unreadable):
            return self.tr("Часть данных хранилища недоступна.")
        if len(self._rows) > _RESULT_LIMIT:
            return self.tr("Показано {visible} из {total}. Уточните поиск.").format(
                visible=_RESULT_LIMIT, total=len(self._rows),
            )
        return ""

    def _selected(self):
        return [self._rows[index.row()][3] for index in self.table.selectionModel().selectedRows()
                if index.row() < len(self._rows)]

    def _buttons(self):
        category = self.category.currentData()
        selected = self._selected()
        is_history = category == "history"
        data = self._data
        root = data.roots.path(category) if data else None
        available = not self._busy and data is not None
        self.refresh_btn.setEnabled(not self._busy)
        self.output_btn.setEnabled(not self._busy)
        self.open_btn.setEnabled(bool(available and root))
        self.restore_btn.setVisible(is_history)
        self.restore_btn.setEnabled(bool(available and is_history and any(
            row.get("deleted_at") is not None for row in selected
        )))
        self.retry_btn.setVisible(self._retry is not None)
        self.retry_btn.setEnabled(not self._busy)
        if is_history:
            can_remove = any(row.get("result") and row.get("deleted_at") is None for row in selected)
            title = "Удалить запись"
        elif category == "cache":
            can_remove = any(not row[3].blocker for row in self._rows)
            title = "Очистить кэш миниатюр"
        else:
            can_remove = any(not item.blocker for item in selected)
            title = "Переместить файлы в корзину"
        self.remove_btn.setEnabled(bool(available and can_remove))
        self.remove_btn.setText(self.tr(title))

    def _open_folder(self):
        root = self._data.roots.path(self.category.currentData()) if self._data else None
        if root and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(root))):
            self.status.setText(self.tr("Не удалось открыть папку"))

    def _choose_output(self):
        start = str(self._data.roots.outputs) if self._data and self._data.roots.outputs else ""
        chosen = QFileDialog.getExistingDirectory(self, self.tr("Папка результатов ComfyUI"), start)
        if chosen:
            options = {**self.config.cfg.get("ieditor", {}), "storage_output_dir": chosen}
            self.config.update({"ieditor": options})
            self.refresh()

    def _confirm(self, title, labels, bytes_count=None):
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle(self.tr(title))
        message = self.tr("Выбрано элементов: {count}").format(count=len(labels))
        if bytes_count is not None:
            message += f" · {_size(bytes_count)}"
        dialog.setText(message)
        dialog.setInformativeText("\n".join(labels[:4]))
        dialog.setDetailedText("\n".join(labels))
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return dialog.exec() == QMessageBox.StandardButton.Ok

    def _remove(self):
        category = self.category.currentData()
        if category == "history":
            self._metadata(False)
            return
        source = [row[3] for row in self._rows] if category == "cache" else self._selected()
        items = [item for item in source if not item.blocker]
        if items and self._confirm("Переместить файлы в корзину", [str(item.path) for item in items],
                                   sum(item.size for item in items)):
            self._run_files(items)

    def _run_files(self, items):
        config = self.config.cfg

        def move():
            failed = storage.recycle_selection(config, items)
            remaining = [entry.item for entry in failed]
            return (lambda: self._run_files(remaining)) if remaining else None, [
                (str(entry.item.path), entry.reason) for entry in failed
            ]

        self._run(move, "mutation")

    def _metadata(self, restore):
        items = [
            row for row in self._selected()
            if row.get("result") and (row.get("deleted_at") is not None) == restore
        ]
        labels = [str(row.get("prompt") or row["prompt_id"]) for row in items]
        if items and self._confirm("Восстановить запись" if restore else "Удалить запись", labels):
            self._run_metadata(items, restore)

    def _run_metadata(self, items, restore):
        def update():
            failed = []
            report = []
            for row in items:
                outcome = storage.update_metadata(row["prompt_id"], restore)
                if outcome != "ok":
                    failed.append(row)
                    report.append((str(row.get("prompt") or row["prompt_id"]), outcome))
            return (lambda: self._run_metadata(failed, restore)) if failed else None, report

        self._run(update, "mutation")

    def _retry_failed(self):
        if self._retry:
            self._retry()

    def retranslate_ui(self):
        for index, (_, label) in enumerate(_CATEGORIES):
            self.category.setItemText(index, self.tr(label))
        self.search.setPlaceholderText(self.tr("Поиск по записям и файлам"))
        self.table.setHorizontalHeaderLabels([self.tr("Запись или файл"), self.tr("Объём"), self.tr("Состояние")])
        self.open_btn.setText(self.tr("Открыть папку"))
        self.output_btn.setText(self.tr("Папка результатов…"))
        self.refresh_btn.setText(self.tr("Обновить"))
        self.restore_btn.setText(self.tr("Восстановить запись"))
        self.retry_btn.setText(self.tr("Повторить незавершённые"))
        self._render()
