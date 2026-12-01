import copy
import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QAbstractItemView, QApplication

from comfyui_studio.manga.errors import BatchError, PageError
from comfyui_studio.manga.pipeline import inspect_saved_errors, process
from comfyui_studio.manga.project import Project
from comfyui_studio.manga.regions import refine_white_boxes
from comfyui_studio.manga.window import DEFAULTS, MangaWindow


def blocks_with_tiny_eighth():
    blocks = [{"bbox": [100, 100, 900, 800], "source": "Text", "target": "Текст"} for _ in range(7)]
    blocks.append({"bbox": [687.5, 640.38, 690.92, 688.65], "source": "になりたくて!", "target": "Хочу стать таким!"})
    return blocks


def test_layout_reports_all_bad_blocks_and_continues_other_pages(project):
    project.pages[0].update(stage="translated", blocks=blocks_with_tiny_eighth())
    project.pages[1].update(stage="translated", blocks=[{"bbox": [100, 100, 900, 800], "source": "Good", "target": "Готово"}])
    checkpoints = []
    with pytest.raises(BatchError) as error:
        process(project, [0, 1], "render", DEFAULTS, None, None, threading.Event(),
                lambda *args: None, lambda index, page: checkpoints.append((index, page)))
    failure = error.value.errors[0]
    assert failure.page_index == 0 and failure.issues[0]["block_index"] == 7
    assert "блок 8" in str(failure) and "になりたくて!" in str(failure)
    restored = Project.open(project.manifest)
    assert restored.pages[0]["stage"] == "translated"
    assert restored.pages[0]["error_details"]["issues"][0]["block_index"] == 7
    assert restored.pages[1]["stage"] == "ready" and restored.output(1).is_file()
    assert [item[0] for item in checkpoints] == [0, 1]


def test_old_generic_error_is_resolved_without_redoing_ocr_or_translation(project):
    project.pages[0].update(stage="translated", blocks=blocks_with_tiny_eighth(),
                            error="Перевод не помещается в блок.")
    project.save()
    before = project.manifest.read_bytes()
    restored = inspect_saved_errors(Project.open(project.manifest))
    assert restored.pages[0]["error_details"]["issues"][0]["block_index"] == 7
    assert "блок 8" in restored.pages[0]["error"]
    assert project.manifest.read_bytes() == before


def test_error_selects_page_and_table_row_without_modal_dialog(project, qtbot):
    project.pages[1].update(stage="translated", blocks=blocks_with_tiny_eighth(), error="old")
    inspect_saved_errors(project)
    window = MangaWindow()
    qtbot.addWidget(window)
    window._opened(project)
    window._refresh()
    window.show()
    window._error(BatchError([PageError(**project.pages[1]["error_details"])]))
    assert window.pages.currentRow() == 1
    assert window.blocks.currentRow() == 7
    assert window.tabs.currentIndex() == 0
    assert not window.error_group.isHidden()
    assert "блок 8" in window.error_label.text()
    assert 7 in window.canvas.error_boxes
    assert window.canvas.boxes[7].pen().color().name() == "#ef5350"
    qtbot.wait(20)
    assert window.canvas.focused_box == 7
    assert QApplication.activeModalWidget() is None
    before = copy.deepcopy(project.pages[1]["blocks"][7])
    window._redraw_frame()
    assert window.canvas.replacement_index == 7
    window._replace_frame(7, [500, 500, 900, 700])
    revised = Project.open(project.manifest).pages[1]["blocks"][7]
    assert revised["bbox"] == [500, 500, 900, 700]
    assert revised["source"] == before["source"] and revised["target"] == before["target"]


def test_worker_keeps_event_loop_browsing_and_result_callbacks_on_gui_thread(project, qtbot, monkeypatch):
    window = MangaWindow()
    qtbot.addWidget(window)
    window._opened(project)
    window._refresh()
    window.show()
    window.scope.setCurrentIndex(1)
    started, release = threading.Event(), threading.Event()
    seen, ticks = [], []
    gui_thread = threading.get_ident()

    class Model:
        def bind(self, *args):
            pass

        def recognize(self, *args):
            seen.append(threading.get_ident())
            started.set()
            release.wait(2)
            return [{"bbox": [100, 100, 900, 800], "source": "New OCR", "target": ""}]

    monkeypatch.setattr(window, "_model", lambda *args: Model())
    monkeypatch.setattr(window, "_cleaner", lambda *args: SimpleNamespace())
    timer = QTimer(window)
    timer.setInterval(10)
    timer.timeout.connect(lambda: ticks.append(threading.get_ident()))
    timer.start()
    window.run_action("recognize")
    try:
        qtbot.waitUntil(started.is_set)
        qtbot.waitUntil(lambda: len(ticks) >= 5)
        assert window.tabs.isEnabled() and window.pages.isEnabled() and window.canvas.isEnabled()
        assert window.blocks.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
        assert not window.add_button.isEnabled()
        window.pages.setCurrentRow(1)
        assert window.pages.currentRow() == 1 and window._displayed_index == 1
        # Worker mutations cannot affect the browsable project before a checkpoint.
        assert not window.project.pages[0]["blocks"]
        assert seen[0] != gui_thread and set(ticks) == {gui_thread}
    finally:
        release.set()
        qtbot.waitUntil(lambda: window.worker is None)
        timer.stop()
    assert window.project.pages[0]["stage"] == "recognized"
    assert window.project.pages[0]["blocks"][0]["source"] == "New OCR"
    assert window.project.pages[1]["stage"] == "pending"
    callbacks = []
    window._start(lambda _: "ok", lambda result: callbacks.append((threading.get_ident(), result)))
    qtbot.waitUntil(lambda: window.worker is None)
    assert callbacks == [(gui_thread, "ok")]


def test_stop_button_is_available_while_background_request_waits(project, qtbot):
    window = MangaWindow()
    qtbot.addWidget(window)
    window._opened(project)
    window._refresh()
    window.show()
    started = threading.Event()
    def task(worker):
        started.set()
        worker.cancel.wait(2)
        return worker.cancel.is_set()
    results = []
    window._start(task, results.append)
    qtbot.waitUntil(started.is_set)
    assert window.cancel_button.isEnabled()
    qtbot.mouseClick(window.cancel_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: window.worker is None)
    assert results == [True]


def test_white_sliver_cannot_collapse_a_large_text_box(project):
    from PySide6.QtGui import QColor, QPainter
    image = project.image(0)
    image.fill(QColor("black"))
    painter = QPainter(image)
    painter.fillRect(146, 150, 9, 100, QColor("white"))
    painter.end()
    block = {"bbox": [100, 100, 900, 900], "source": "Text", "target": "Текст"}
    refined = refine_white_boxes(image, [copy.deepcopy(block)])[0]["bbox"]
    assert refined[2] - refined[0] >= 400
    assert refined[3] - refined[1] >= 400
