"""Exact lettering at original resolution; only approved text boxes are changed."""

import os
import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QTextLayout, QTextOption

from .errors import Cancelled, LayoutError
from .fonts import checked_font


def pixel_box(box, image):
    x0, y0, x1, y1 = box
    return QRectF(x0 * image.width() / 1000, y0 * image.height() / 1000,
                  (x1 - x0) * image.width() / 1000, (y1 - y0) * image.height() / 1000)


def text_layout(text, family, size, width):
    font = checked_font(family)
    font.setPixelSize(size)
    layout = QTextLayout(text, font)
    option = QTextOption(Qt.AlignmentFlag.AlignHCenter)
    option.setWrapMode(QTextOption.WrapMode.WordWrap)
    layout.setTextOption(option)
    layout.beginLayout()
    height = 0.0
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        line.setPosition(QPointF(0, height))
        height += line.height()
    layout.endLayout()
    return layout, height


def fit_text(text, rect, family, cancel=None):
    # Pixel sizes scale with the original page, independently of monitor DPI.
    maximum = min(160, max(8, int(rect.height() * 0.7)))
    low, high = 4, maximum
    best = None
    while low <= high:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Вёрстка остановлена. Прогресс сохранён.")
        size = (low + high) // 2
        layout, height = text_layout(text.replace("\n", "\u2028"), family, size, rect.width())
        if height <= rect.height() and all(layout.lineAt(i).naturalTextWidth() <= rect.width() + 0.5
                                         for i in range(layout.lineCount())):
            best = layout, height
            low = size + 1
        else:
            high = size - 1
    if best is not None:
        return best
    raise ValueError("Перевод не помещается в блок. Увеличьте рамку или сократите текст.")


def prepare_layouts(original, blocks, family="Segoe UI", cancel=None):
    layouts, issues = [], []
    for index, block in enumerate(blocks):
        if cancel is not None and cancel.is_set():
            raise Cancelled("Вёрстка остановлена. Прогресс сохранён.")
        rect = pixel_box(block["bbox"], original)
        try:
            if not block["target"].strip():
                raise ValueError("Сначала переведите этот блок.")
            if rect.width() < 5 or rect.height() < 5:
                raise ValueError("Рамка слишком мала для вёрстки. Увеличьте её или удалите ненужный блок.")
            inset = max(1, min(rect.width(), rect.height()) * 0.045)
            inner = rect.adjusted(inset, inset, -inset, -inset)
            layout, height = fit_text(block["target"], inner, family, cancel)
            layouts.append((rect, inner, layout, height))
        except ValueError as error:
            issues.append({"block_index": index, "reason": str(error), "source": block["source"],
                           "target": block["target"], "bbox": list(block["bbox"]),
                           "width": round(rect.width(), 2), "height": round(rect.height(), 2)})
    if issues:
        raise LayoutError(issues)
    return layouts


def render_page(original, blocks, family="Segoe UI", cleaned=None, cancel=None, layouts=None):
    if layouts is None:
        layouts = prepare_layouts(original, blocks, family, cancel)
    result = original.copy()
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    try:
        for rect, inner, layout, height in layouts:
            if cancel is not None and cancel.is_set():
                raise Cancelled("Вёрстка остановлена. Прогресс сохранён.")
            painter.save()
            painter.setClipRect(rect)
            if cleaned is None:
                painter.fillRect(rect, QColor("white"))
            else:
                # The diffusion model never replaces pixels outside text boxes.
                painter.drawImage(rect, cleaned, rect)
            painter.setPen(QColor("black"))
            layout.draw(painter, QPointF(inner.x(), inner.y() + (inner.height() - height) / 2))
            painter.restore()
    finally:
        painter.end()
    return result


def save_image(image, destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    image_format = destination.suffix.lstrip(".").upper()
    if image_format == "JPG":
        image_format = "JPEG"
    fd, name = tempfile.mkstemp(dir=destination.parent, suffix=destination.suffix)
    os.close(fd)
    pending = Path(name)
    try:
        if not image.save(str(pending), image_format, 98):
            raise ValueError(f"Не удалось записать страницу в формате {image_format}.")
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)
