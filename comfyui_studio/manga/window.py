"""Native Studio window: page review, editable OCR boxes, local model settings."""

import copy
import json
import logging
import os
import threading
import zipfile
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QThread, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFontComboBox,
    QFormLayout,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from comfyui_studio.app_paths import launcher_data_dir, studio_data_dir
from comfyui_studio.errors import ComfyUIError
from comfyui_studio.jsonfile import atomic_write_json
from comfyui_studio.themes.theme_manager import ThemeManager

from .archive import export_archive
from .comfy import KleinCleaner
from .errors import BatchError, Cancelled, PageError
from .fonts import prepare_fonts
from .inference import LocalModel
from .pipeline import inspect_saved_errors, process
from .project import Project, validate_blocks

log = logging.getLogger(__name__)
STAGES = {"pending": "Ожидает OCR", "recognized": "Распознана", "translated": "Переведена", "ready": "Готова"}
PHASES = {"recognize": "Распознавание", "translate": "Перевод", "render": "Вёрстка", "done": "Готово"}
DEFAULTS = {
    "url": "http://127.0.0.1:1234/v1", "ocr_model": "", "translation_model": "",
    "comfy_url": "http://127.0.0.1:8188", "language": "Русский", "direction": "rtl",
    "font": "Segoe UI", "cleanup": "white", "glossary": "",
    "model": "flux-2-klein-9b_finalcut_fp16.safetensors",
    "encoder": "qwen_3_8b_fp8mixed.safetensors", "vae": "flux2-vae.safetensors",
    "auto_start": True, "cli_path": "",
}


class Worker(QThread):
    progress = Signal(int, int, int, str)
    result = Signal(object)
    failed = Signal(object)
    message = Signal(str)
    page_changed = Signal(int, object)

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task, self.cancel = task, threading.Event()

    def run(self):
        try:
            self.result.emit(self.task(self))
        except Cancelled as error:
            self.failed.emit(error)
        except (OSError, ValueError, RuntimeError, ComfyUIError,
                zipfile.BadZipFile, zipfile.LargeZipFile) as error:
            log.exception("Manga Studio task failed")
            self.failed.emit(error)


class PageCanvas(QGraphicsView):
    selected = Signal(int)
    added = Signal(list)
    replaced = Signal(int, list)

    def __init__(self):
        super().__init__()
        prepare_fonts()
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setBackgroundBrush(QColor("#202124"))
        self.image_size = None
        self.boxes = []
        self.error_boxes = set()
        self.focused_box = None
        self.add_mode = False
        self.replacement_index = None
        self.start_point = None
        self.rubber = None

    def display(self, image, blocks, selected=-1, error_boxes=(), reset_view=True):
        self.scene().clear()
        self.rubber = None
        self.image_size = image.size()
        self.scene().addPixmap(QPixmap.fromImage(image))
        self.boxes = []
        self.error_boxes = set(error_boxes)
        for index, block in enumerate(blocks):
            x0, y0, x1, y1 = block["bbox"]
            rect = QRectF(x0 * image.width() / 1000, y0 * image.height() / 1000,
                          (x1 - x0) * image.width() / 1000, (y1 - y0) * image.height() / 1000)
            pen = self.box_pen(index, selected)
            pen.setCosmetic(True)
            item = self.scene().addRect(rect, pen)
            item.setData(0, index)
            label = self.scene().addText(str(index + 1))
            label.setDefaultTextColor(QColor("#ffba55"))
            label.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            label.setPos(rect.topLeft())
            self.boxes.append(item)
        self.setSceneRect(QRectF(image.rect()))
        if reset_view:
            self.focused_box = None
            self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def box_pen(self, index, selected):
        color = "#ef5350" if index in self.error_boxes else "#ffba55" if index == selected else "#309bd3"
        pen = QPen(QColor(color), 3 if index in self.error_boxes or index == selected else 2)
        pen.setCosmetic(True)
        return pen

    def focus_box(self, index):
        if 0 <= index < len(self.boxes):
            self.focused_box = index
            rect = self.boxes[index].rect()
            margin = max(60, min(rect.width(), rect.height()) * 0.4)
            self.fitInView(rect.adjusted(-margin, -margin, margin, margin), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.image_size:
            if self.focused_box is not None:
                self.focus_box(self.focused_box)
            else:
                self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def wheelEvent(self, event):
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        scale = self.transform().m11() * factor
        if 0.03 < scale < 8:
            self.scale(factor, factor)
        event.accept()

    def mousePressEvent(self, event):
        if (self.add_mode or self.replacement_index is not None) and self.image_size and event.button() == Qt.MouseButton.LeftButton:
            self.start_point = self.mapToScene(event.position().toPoint())
            self.rubber = self.scene().addRect(QRectF(self.start_point, self.start_point), QPen(QColor("#ffba55"), 2))
            event.accept()
            return
        point = self.mapToScene(event.position().toPoint())
        for i, item in enumerate(self.boxes):
            if item.rect().contains(point):
                self.selected.emit(i)
                break
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.rubber is not None and self.start_point is not None:
            self.rubber.setRect(QRectF(self.start_point, self.mapToScene(event.position().toPoint())).normalized())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.rubber is not None and self.start_point is not None:
            rect = self.rubber.rect().intersected(self.sceneRect())
            self.scene().removeItem(self.rubber)
            self.rubber, self.start_point = None, None
            if rect.width() > 5 and rect.height() > 5:
                box = [round(rect.left() / self.image_size.width() * 1000, 2),
                       round(rect.top() / self.image_size.height() * 1000, 2),
                       round(rect.right() / self.image_size.width() * 1000, 2),
                       round(rect.bottom() / self.image_size.height() * 1000, 2)]
                if self.replacement_index is not None:
                    index, self.replacement_index = self.replacement_index, None
                    self.setCursor(Qt.CursorShape.ArrowCursor)
                    self.replaced.emit(index, box)
                else:
                    self.added.emit(box)
            return
        super().mouseReleaseEvent(event)


class MangaWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Manga Studio — ComfyUI Studio")
        self.resize(1420, 940)
        self.setMinimumSize(1050, 700)
        self.project = None
        self.worker = None
        self.loading = False
        self._displayed_index = -1
        self._result_callback = None
        self._last_failure = None
        self._pending_saved_errors = False
        self._error_records = []
        self.settings_path = Path(studio_data_dir()) / "manga" / "settings.json"
        self.settings = self._load_settings()
        self.theme_manager = ThemeManager()
        self._build()
        self.theme_manager.apply_theme(self.theme_manager.current_theme(), QApplication.instance())
        self.statusBar().showMessage("Откройте CBZ или сохранённый проект. Исходный архив хранится отдельно.")
        self._refresh()

    def _load_settings(self):
        settings = dict(DEFAULTS)
        try:
            cfg = json.loads((Path(launcher_data_dir()) / "config.json").read_text(encoding="utf-8"))
            settings["comfy_url"] = f"http://127.0.0.1:{int(cfg.get('port', 8188))}"
        except (OSError, ValueError, TypeError):
            pass
        try:
            data = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                settings.update({k: v for k, v in data.items()
                                 if k in DEFAULTS and type(v) is type(DEFAULTS[k])})
        except (OSError, ValueError):
            pass
        return settings

    @staticmethod
    def button(text, callback, layout):
        button = QPushButton(text)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        body = QVBoxLayout(central)
        body.setContentsMargins(18, 16, 18, 12)
        body.setSpacing(12)
        toolbar = QHBoxLayout()
        body.addLayout(toolbar)
        self.open_button = self.button("Открыть CBZ…", self.open_cbz, toolbar)
        self.project_button = self.button("Открыть проект…", self.open_project, toolbar)
        self.save_button = self.button("Сохранить проект", self.save_project, toolbar)
        toolbar.addStretch()
        self.export_button = self.button("Экспорт CBZ…", self.export_cbz, toolbar)
        self.title_label = QLabel("Manga Studio · перевод и вёрстка манги")
        body.addWidget(self.title_label)
        self.error_group = QGroupBox("Требует исправления")
        error_layout = QVBoxLayout(self.error_group)
        error_row = QHBoxLayout()
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        error_row.addWidget(self.error_label, 1)
        self.redraw_button = self.button("Перерисовать рамку", self._redraw_frame, error_row)
        self.edit_translation_button = self.button("Изменить перевод", self._edit_translation, error_row)
        self.button("Скрыть", self.error_group.hide, error_row)
        error_layout.addLayout(error_row)
        self.issue_list = QListWidget()
        self.issue_list.setMaximumHeight(90)
        self.issue_list.currentRowChanged.connect(self._jump_to_issue)
        error_layout.addWidget(self.issue_list)
        self.error_group.hide()
        body.addWidget(self.error_group)
        self.tabs = QTabWidget()
        body.addWidget(self.tabs, 1)
        review = QWidget()
        layout = QHBoxLayout(review)
        layout.setContentsMargins(8, 8, 8, 8)
        splitter = QSplitter()
        layout.addWidget(splitter)
        self.pages = QListWidget()
        self.pages.setMinimumWidth(160)
        self.pages.setMaximumWidth(240)
        self.pages.currentRowChanged.connect(self._show_page)
        splitter.addWidget(self.pages)
        editor = QWidget()
        editor_layout = QVBoxLayout(editor)
        editor_layout.setContentsMargins(6, 0, 0, 0)
        actions = QHBoxLayout()
        self.preview = QCheckBox("Результат")
        self.preview.toggled.connect(self._show_page)
        actions.addWidget(self.preview)
        self.add_button = self.button("Добавить рамку", self._toggle_add, actions)
        self.add_button.setCheckable(True)
        self.delete_button = self.button("Удалить блок", self._delete_block, actions)
        self.up_button = self.button("Выше", lambda: self._move_block(-1), actions)
        self.down_button = self.button("Ниже", lambda: self._move_block(1), actions)
        actions.addStretch()
        actions.addWidget(QLabel("Колесо — масштаб · рамки: 0…1000"))
        editor_layout.addLayout(actions)
        vertical = QSplitter(Qt.Orientation.Vertical)
        self.canvas = PageCanvas()
        self.canvas.selected.connect(self._select_block)
        self.canvas.added.connect(self._add_block)
        self.canvas.replaced.connect(self._replace_frame)
        vertical.addWidget(self.canvas)
        self.blocks = QTableWidget(0, 3)
        self.blocks.setHorizontalHeaderLabels(["Оригинал", "Перевод", "Рамка x0, y0, x1, y1"])
        self.blocks.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.blocks.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.blocks.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.blocks.setWordWrap(True)
        self.blocks.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.blocks.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.blocks.cellChanged.connect(self._edit_block)
        self.blocks.currentCellChanged.connect(lambda *_: self._highlight())
        vertical.addWidget(self.blocks)
        vertical.setSizes([540, 220])
        editor_layout.addWidget(vertical)
        splitter.addWidget(editor)
        splitter.setStretchFactor(1, 1)
        self.tabs.addTab(review, "Страницы и текст")
        self._build_settings()
        controls = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.addItem("Вся глава", "all")
        self.scope.addItem("Текущая страница", "current")
        controls.addWidget(self.scope)
        self.run_buttons = []
        for label, action in [("Обработать / продолжить", "all"), ("Распознать", "recognize"),
                              ("Перевести", "translate"), ("Сверстать", "render")]:
            self.run_buttons.append(self.button(label, lambda _=False, a=action: self.run_action(a), controls))
        controls.addStretch()
        self.cancel_button = self.button("Остановить", self._cancel, controls)
        body.addLayout(controls)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        body.addWidget(self.progress_bar)

    def _build_settings(self):
        settings_tab = QWidget()
        layout = QVBoxLayout(settings_tab)
        model_group = QGroupBox("Распознавание и перевод · локальный API")
        form = QFormLayout(model_group)
        self.fields = {}
        for key, label in [("url", "API моделей"), ("ocr_model", "Модель OCR (с поддержкой изображений)"),
                           ("translation_model", "Модель перевода"), ("language", "Язык перевода")]:
            if key.endswith("model"):
                field = QComboBox()
                field.setEditable(True)
                field.setCurrentText(self.settings[key])
            else:
                field = QLineEdit(self.settings[key])
            self.fields[key] = field
            form.addRow(label, field)
        self.token = QLineEdit(os.environ.get("MANGA_API_TOKEN", os.environ.get("LM_API_TOKEN", "")))
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Если требуется; не сохраняется на диск")
        form.addRow("API-токен", self.token)
        self.auto_start = QCheckBox("Автоматически запускать LM Studio, сервер и выбранную модель")
        self.auto_start.setChecked(self.settings["auto_start"])
        form.addRow(self.auto_start)
        self.fields["cli_path"] = QLineEdit(self.settings["cli_path"])
        self.fields["cli_path"].setPlaceholderText("Автоопределение · обычно %USERPROFILE%/.lmstudio/bin/lms.exe")
        form.addRow("Путь к lms.exe", self.fields["cli_path"])
        row = QHBoxLayout()
        self.models_button = self.button("Обновить список моделей", self.refresh_models, row)
        self.check_button = self.button("Проверить подключения", self.check_connections, row)
        form.addRow(row)
        help_label = QLabel(
            "Выберите установленную Qwen3-VL-4B/8B Instruct с vision projector. "
            "При локальном адресе LM Studio и сервер запускаются автоматически. "
            "«Обновить список моделей» также запускает сервер. Одна VL-модель может выполнять оба этапа.\n"
            "qwen_3_8b_fp8mixed.safetensors — энкодер FLUX; его указывают ниже, а не в поле OCR."
        )
        help_label.setWordWrap(True)
        form.addRow(help_label)
        layout.addWidget(model_group)
        render_group = QGroupBox("Очистка и вёрстка")
        form = QFormLayout(render_group)
        self.cleanup = QComboBox()
        self.cleanup.addItem("Белые баблы · быстро, без GPU", "white")
        self.cleanup.addItem("FLUX Klein · восстановление фона через ComfyUI", "klein")
        self.cleanup.setCurrentIndex(max(0, self.cleanup.findData(self.settings["cleanup"])))
        form.addRow("Очистка текста", self.cleanup)
        self.font = QFontComboBox()
        self.font.setCurrentText(self.settings["font"])
        form.addRow("Шрифт перевода", self.font)
        self.direction = QComboBox()
        self.direction.addItem("Справа налево (манга)", "rtl")
        self.direction.addItem("Слева направо", "ltr")
        self.direction.setCurrentIndex(max(0, self.direction.findData(self.settings["direction"])))
        form.addRow("Порядок чтения", self.direction)
        for key, label in [("comfy_url", "ComfyUI"), ("model", "Диффузионная модель"),
                           ("encoder", "Текстовый энкодер"), ("vae", "VAE")]:
            field = QLineEdit(self.settings[key])
            self.fields[key] = field
            form.addRow(label, field)
        hint = QLabel("Перед вёрсткой проверьте рамки: очистка меняет только пиксели внутри них. "
                      "Klein удаляет исходные надписи, перевод набирается шрифтом. "
                      "Для экономии VRAM выполняйте OCR/перевод, затем выгрузите модель LM Studio и запустите вёрстку.")
        hint.setWordWrap(True)
        form.addRow(hint)
        layout.addWidget(render_group)
        self.glossary = QPlainTextEdit(self.settings["glossary"])
        self.glossary.setPlaceholderText("Глоссарий: имена, термины и их перевод. Например: Cid = Сид")
        self.glossary.setMaximumHeight(100)
        layout.addWidget(self.glossary)
        self.partial = QCheckBox("Разрешить частичный экспорт: неготовые страницы оставить в оригинале")
        layout.addWidget(self.partial)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(settings_tab)
        self.tabs.addTab(scroll, "Модели и вёрстка")

    def _settings(self):
        settings = {k: field.currentText().strip() if isinstance(field, QComboBox) else field.text().strip()
                    for k, field in self.fields.items()}
        settings.update(cleanup=self.cleanup.currentData(), font=self.font.currentText(),
                        direction=self.direction.currentData(), glossary=self.glossary.toPlainText(),
                        auto_start=self.auto_start.isChecked())
        if not settings["language"]:
            raise ValueError("Укажите язык перевода.")
        return settings

    def _model(self, settings, timeout=300):
        return LocalModel(settings["url"], self.token.text().strip(), timeout,
                          auto_start=settings["auto_start"], cli_path=settings["cli_path"])

    def _bind_model(self, model, worker):
        folder = self.project.folder if self.project else Path(studio_data_dir()) / "manga"
        model.bind(worker.cancel, worker.message.emit, folder / "diagnostics")

    def _cleaner(self, settings, cancel):
        return KleinCleaner(settings["comfy_url"], settings["model"], settings["encoder"], settings["vae"], cancel)

    def _busy(self, busy):
        # Browsing, selection, scrolling and zoom remain available during work.
        # Only mutations are disabled; the worker owns a separate project snapshot.
        self.tabs.widget(1).setEnabled(not busy)
        self.blocks.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers if busy
                                    else QAbstractItemView.EditTrigger.DoubleClicked
                                    | QAbstractItemView.EditTrigger.EditKeyPressed
                                    | QAbstractItemView.EditTrigger.AnyKeyPressed)
        for button in (self.add_button, self.delete_button, self.up_button, self.down_button):
            button.setEnabled(not busy and self.project is not None)
        self.canvas.add_mode = not busy and self.add_button.isChecked()
        self.redraw_button.setEnabled(not busy)
        self.edit_translation_button.setEnabled(not busy)
        if busy:
            self.canvas.replacement_index = None
        for button in [self.open_button, self.project_button, self.models_button, self.check_button]:
            button.setEnabled(not busy)
        for button in [self.save_button, self.export_button, *self.run_buttons]:
            button.setEnabled(not busy and self.project is not None)
        self.scope.setEnabled(not busy)
        self.cancel_button.setEnabled(busy)

    def _start(self, task, callback):
        if self.worker is not None:
            return
        worker = Worker(task, self)
        self.worker = worker
        self._result_callback = callback
        self._last_failure = None
        self.error_group.hide()
        queued = Qt.ConnectionType.QueuedConnection
        worker.progress.connect(self._progress, queued)
        worker.message.connect(self._worker_message, queued)
        worker.result.connect(self._worker_result, queued)
        worker.failed.connect(self._worker_failed, queued)
        worker.page_changed.connect(self._page_changed, queued)
        worker.finished.connect(self._finished, queued)
        self.progress_bar.setRange(0, 0)
        self._busy(True)
        worker.start()

    @Slot(str)
    def _worker_message(self, message):
        self.statusBar().showMessage(message)

    @Slot(object)
    def _worker_result(self, result):
        if self._result_callback:
            self._result_callback(result)

    @Slot(object)
    def _worker_failed(self, error):
        self._last_failure = error

    @Slot(int, object)
    def _page_changed(self, index, page):
        if not self.project or not 0 <= index < len(self.project.pages):
            return
        self.project.pages[index] = page
        self._update_page_item(index)
        self._update_title()
        if self.pages.currentRow() == index:
            self._show_page()

    @Slot()
    def _finished(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        self.progress_bar.setRange(0, 100)
        self._refresh()
        if isinstance(self._last_failure, Cancelled):
            self.statusBar().showMessage(str(self._last_failure))
        elif self._last_failure is not None:
            self._error(self._last_failure)
        elif self._pending_saved_errors:
            errors = [PageError(**{k: page["error_details"][k] for k in ("page_index", "filename", "phase", "issues")})
                      for page in self.project.pages if page.get("error_details")]
            if errors:
                self._error(BatchError(errors))
        self._pending_saved_errors = False
        self._result_callback = None

    def _error(self, error):
        message = str(error)
        self.statusBar().showMessage(message.splitlines()[0])
        failures = error.errors if isinstance(error, BatchError) else [error] if isinstance(error, PageError) else []
        if not failures and hasattr(error, "page_index") and self.project:
            detail = self.project.pages[error.page_index].get("error_details")
            if detail:
                failures = [PageError(**detail)]
        self._error_records = [{**failure.details(), **issue} for failure in failures for issue in failure.issues]
        self.error_group.setTitle(f"Требуют исправления: {len(self._error_records)} блоков" if self._error_records else "Требует исправления")
        self.issue_list.blockSignals(True)
        self.issue_list.clear()
        for record in self._error_records:
            block = record.get("block_index")
            label = f"Страница {record['page_index'] + 1}" + (f" · блок {block + 1}" if block is not None else "")
            if "width" in record:
                label += f" · рамка {record['width']:g} × {record['height']:g} px"
            self.issue_list.addItem(label + " · " + record["reason"])
        self.issue_list.blockSignals(False)
        self.issue_list.setVisible(bool(self._error_records))
        self.error_label.setText(message)
        self.error_group.show()
        if self._error_records:
            self.issue_list.setCurrentRow(0)

    def _jump_to_issue(self, row):
        if not self.project or not 0 <= row < len(self._error_records):
            return
        issue = self._error_records[row]
        page_index, block = issue["page_index"], issue.get("block_index")
        if not 0 <= page_index < len(self.project.pages):
            return
        self.tabs.setCurrentIndex(0)
        self.pages.setCurrentRow(page_index)
        if block is not None and 0 <= block < self.blocks.rowCount():
            self.blocks.setCurrentCell(block, 1)
            self.blocks.scrollToItem(self.blocks.item(block, 1))
            self.canvas.focus_box(block)
        self.error_label.setText(str(PageError(page_index, issue["filename"], issue["phase"], [issue])))

    @Slot(int, int, int, str)
    def _progress(self, done, total, index, phase):
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(done)
        self.statusBar().showMessage(f"{PHASES[phase]} · страница {index + 1}/{len(self.project.pages)} · прогресс сохранён после каждого этапа")

    def _cancel(self):
        if self.worker:
            self.worker.cancel.set()
            self.cancel_button.setEnabled(False)
            self.statusBar().showMessage("Остановка после текущего запроса. Завершённые этапы сохранены.")

    def open_cbz(self):
        source, _ = QFileDialog.getOpenFileName(self, "Открыть главу", "", "Comic Book ZIP (*.cbz)")
        if not source:
            return
        parent = QFileDialog.getExistingDirectory(self, "Папка для проекта и результатов", str(Path(source).parent))
        if not parent:
            return
        folder = Path(parent) / (Path(source).stem + ".manga")
        n = 2
        while folder.exists():
            folder = Path(parent) / f"{Path(source).stem}.{n}.manga"
            n += 1
        self._start(lambda _: Project.create(source, folder), self._opened)

    def open_project(self):
        manifest, _ = QFileDialog.getOpenFileName(self, "Открыть проект Manga Studio", "", "Manga project (project.json)")
        if manifest:
            self._start(lambda _: inspect_saved_errors(Project.open(manifest)), self._opened)

    def _opened(self, project):
        self.project = project
        self._displayed_index = -1
        self._pending_saved_errors = True
        saved = project.data.get("settings", {})
        if isinstance(saved, dict):
            self.auto_start.setChecked(saved.get("auto_start", True) is True)
            for key, field in self.fields.items():
                value = saved.get(key)
                if isinstance(value, str):
                    if isinstance(field, QComboBox):
                        field.setCurrentText(value)
                    else:
                        field.setText(value)
            for key, combo in (("cleanup", self.cleanup), ("direction", self.direction)):
                combo.setCurrentIndex(max(0, combo.findData(saved.get(key, DEFAULTS[key]))))
            if isinstance(saved.get("font"), str):
                self.font.setCurrentText(saved["font"])
            if isinstance(saved.get("glossary"), str):
                self.glossary.setPlainText(saved["glossary"])
        self.pages.clear()
        self.statusBar().showMessage(f"Проект: {project.manifest}")

    def save_project(self):
        try:
            settings = self._settings()
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(str(self.settings_path), settings)
            if self.project:
                self.project.data["settings"] = settings
                self.project.save()
            self.statusBar().showMessage("Проект и параметры сохранены.")
        except (OSError, ValueError) as error:
            self._error(str(error))

    def export_cbz(self):
        if not self.project:
            return
        try:
            replacements = self.project.replacements(self.partial.isChecked())
        except ValueError as error:
            self._error(str(error))
            return
        destination, _ = QFileDialog.getSaveFileName(
            self, "Сохранить перевод", str(self.project.folder / (self.project.data["title"] + "_translated.cbz")),
            "Comic Book ZIP (*.cbz)")
        if not destination:
            return
        # Protect both the snapshot and the file originally selected by the user.
        if Path(destination).resolve() in {self.project.source.resolve(), Path(self.project.data["original_path"]).resolve()}:
            self._error("Выберите новый файл, чтобы сохранить исходный CBZ.")
            return
        self._start(lambda _: export_archive(self.project.source, destination, replacements),
                    lambda _: self.statusBar().showMessage(f"Сохранён CBZ: {destination}"))

    def run_action(self, action):
        if not self.project:
            return
        try:
            settings = self._settings()
            model = self._model(settings)
            cleaner = self._cleaner(settings, threading.Event())
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(str(self.settings_path), settings)
            self.project.data["settings"] = settings
            self.project.save()
        except (OSError, ValueError) as error:
            self._error(str(error))
            return
        indexes = list(range(len(self.project.pages))) if self.scope.currentData() == "all" else [self.pages.currentRow()]
        if not indexes or indexes[0] < 0:
            return
        snapshot = Project(self.project.folder, copy.deepcopy(self.project.data))
        def task(worker):
            cleaner.cancel = worker.cancel
            self._bind_model(model, worker)
            process(snapshot, indexes, action, settings, model, cleaner, worker.cancel, worker.progress.emit,
                    worker.page_changed.emit)
        self._start(task, lambda _: self.statusBar().showMessage("Обработка завершена. Проверьте страницы и экспортируйте CBZ."))

    def refresh_models(self):
        try:
            model = self._model(self._settings(), timeout=10)
        except ValueError as error:
            self._error(str(error))
            return
        def task(worker):
            self._bind_model(model, worker)
            return model.models()
        self._start(task, self._models_loaded)

    def _models_loaded(self, names):
        preferred = next((name for name in names if "vl" in name.lower()), names[0] if names else "")
        for key in ("ocr_model", "translation_model"):
            combo = self.fields[key]
            current = combo.currentText()
            combo.clear()
            combo.addItems(names)
            combo.setCurrentText(current or preferred)
        self.statusBar().showMessage(f"API вернул моделей: {len(names)}. Выберите OCR и перевод.")

    def check_connections(self):
        try:
            settings = self._settings()
            model = self._model(settings, timeout=10)
            cleaner = self._cleaner(settings, threading.Event())
        except ValueError as error:
            self._error(str(error))
            return
        def task(worker):
            self._bind_model(model, worker)
            names = model.models()
            lines = [f"API доступен, моделей: {len(names)}."]
            for key in ("ocr_model", "translation_model"):
                name = settings[key]
                lines.append(f"{key}: {name or 'не выбрана'} — {'доступна' if name in names else 'нет в списке API'}")
            if settings["cleanup"] == "klein":
                lines.append(cleaner.check())
            return "\n".join(lines)
        self._start(task, lambda text: QMessageBox.information(self, "Подключения", text))

    def _refresh(self):
        row = self.pages.currentRow()
        self.loading = True
        self.pages.blockSignals(True)
        self.pages.clear()
        if self.project:
            for i in range(len(self.project.pages)):
                self.pages.addItem("")
                self._update_page_item(i)
            self._update_title()
            self.pages.setCurrentRow(max(0, min(row, len(self.project.pages) - 1)))
        self.pages.blockSignals(False)
        self.loading = False
        self._show_page()
        self._busy(self.worker is not None)

    def _update_page_item(self, index):
        page = self.project.pages[index]
        item = self.pages.item(index)
        if item is not None:
            item.setText(f"{index + 1:03d} · {STAGES[page['stage']]}" + (" · Ошибка" if page.get("error") else ""))
            item.setToolTip(page["name"] + ("\n" + page["error"] if page.get("error") else ""))

    def _update_title(self):
        ready = sum(p["stage"] == "ready" for p in self.project.pages)
        self.title_label.setText(f"{self.project.data['title']} · {len(self.project.pages)} страниц · готово {ready} · {self.project.folder}")

    def _show_page(self, *_):
        if self.loading or not self.project or self.pages.currentRow() < 0:
            return
        index = self.pages.currentRow()
        page = self.project.pages[index]
        same_page = self._displayed_index == index
        if not same_page:
            self.canvas.replacement_index = None
        selected = self.blocks.currentRow() if same_page else -1
        self._displayed_index = index
        error_boxes = {issue["block_index"] for issue in page.get("error_details", {}).get("issues", [])
                       if isinstance(issue.get("block_index"), int)}
        self.loading = True
        self.blocks.setRowCount(len(page["blocks"]))
        for row, block in enumerate(page["blocks"]):
            for column, value in enumerate((block["source"], block["target"], ", ".join(f"{v:g}" for v in block["bbox"]))):
                self.blocks.setItem(row, column, QTableWidgetItem(value))
                if row in error_boxes:
                    self.blocks.item(row, column).setBackground(QColor(239, 83, 80, 45))
        self.blocks.resizeRowsToContents()
        if 0 <= selected < self.blocks.rowCount():
            self.blocks.setCurrentCell(selected, 1)
        self.loading = False
        try:
            image = QImage(str(self.project.output(index))) if self.preview.isChecked() and page["stage"] == "ready" and page["blocks"] else self.project.image(index)
            if image.isNull():
                raise ValueError("Файл результата не найден. Повторите вёрстку.")
            self.canvas.display(image, page["blocks"], self.blocks.currentRow(), error_boxes, not same_page)
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            self.statusBar().showMessage(str(error))

    def _highlight(self):
        for i, item in enumerate(self.canvas.boxes):
            item.setPen(self.canvas.box_pen(i, self.blocks.currentRow()))

    def _select_block(self, row):
        self.blocks.setCurrentCell(row, 1)

    def _toggle_add(self):
        self.canvas.replacement_index = None
        self.canvas.add_mode = self.add_button.isChecked()
        self.canvas.setCursor(Qt.CursorShape.CrossCursor if self.canvas.add_mode else Qt.CursorShape.ArrowCursor)

    def _redraw_frame(self):
        row = self.blocks.currentRow()
        if self.worker is not None or not self.project or row < 0:
            return
        self.add_button.setChecked(False)
        self.canvas.add_mode = False
        self.canvas.replacement_index = row
        self.canvas.setCursor(Qt.CursorShape.CrossCursor)
        self.statusBar().showMessage(f"Блок {row + 1}: выделите мышью новую рамку вокруг всей исходной надписи.")

    def _replace_frame(self, row, box):
        if self.worker is not None or not self.project:
            return
        index = self.pages.currentRow()
        if not 0 <= row < len(self.project.pages[index]["blocks"]):
            return
        try:
            block = {**self.project.pages[index]["blocks"][row], "bbox": box}
            self.project.pages[index]["blocks"][row] = validate_blocks([block])[0]
            self._changed(index)
            self.blocks.setCurrentCell(row, 1)
            self.statusBar().showMessage(f"Рамка блока {row + 1} обновлена. Повторите «Сверстать» для этой страницы.")
        except ValueError as error:
            self._error(error)

    def _edit_translation(self):
        row = self.blocks.currentRow()
        if self.worker is None and row >= 0:
            self.blocks.setCurrentCell(row, 1)
            self.blocks.editItem(self.blocks.item(row, 1))

    def _add_block(self, box):
        if not self.project or self.worker is not None:
            return
        index = self.pages.currentRow()
        self.project.pages[index]["blocks"].append({"bbox": box, "source": "", "target": ""})
        self._changed(index)
        self.blocks.setCurrentCell(self.blocks.rowCount() - 1, 0)

    def _delete_block(self):
        row = self.blocks.currentRow()
        if self.project and row >= 0 and self.worker is None:
            index = self.pages.currentRow()
            self.project.pages[index]["blocks"].pop(row)
            self._changed(index)

    def _move_block(self, delta):
        row = self.blocks.currentRow()
        if not self.project or row < 0 or self.worker is not None:
            return
        index = self.pages.currentRow()
        blocks = self.project.pages[index]["blocks"]
        target = row + delta
        if 0 <= target < len(blocks):
            blocks[row], blocks[target] = blocks[target], blocks[row]
            self._changed(index)
            self.blocks.setCurrentCell(target, 1)

    def _edit_block(self, row, column):
        if self.loading or not self.project or self.worker is not None:
            return
        index = self.pages.currentRow()
        block = dict(self.project.pages[index]["blocks"][row])
        value = self.blocks.item(row, column).text()
        try:
            if column == 2:
                block["bbox"] = [float(v.strip()) for v in value.split(",")]
            else:
                block["source" if column == 0 else "target"] = value
                if column == 0:
                    block["target"] = ""
            self.project.pages[index]["blocks"][row] = validate_blocks([block])[0]
            self._changed(index)
        except (OSError, ValueError) as error:
            self._show_page()
            self._error(str(error))

    def _changed(self, index):
        try:
            self.project.invalidate(index)
            self.error_group.hide()
            self._refresh()
        except OSError as error:
            self._error(str(error))

    def closeEvent(self, event):
        if self.worker is not None:
            self._cancel()
            event.ignore()
            return
        self.save_project()
        event.accept()


def create_window():
    return MangaWindow()
