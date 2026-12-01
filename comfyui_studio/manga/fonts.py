"""Font fallback for Windows Qt offscreen runs and deterministic Cyrillic output."""

import os
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics

_prepared = False


def prepare_fonts():
    global _prepared
    if _prepared:
        return
    if not QFontDatabase.families():
        directory = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for name in ("segoeui.ttf", "arial.ttf", "tahoma.ttf"):
            path = directory / name
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))
    _prepared = True


def checked_font(family):
    prepare_fonts()
    font = QFont(family)
    metrics = QFontMetrics(font)
    if not metrics.inFontUcs4(ord("Я")) or not metrics.inFontUcs4(ord("A")):
        raise ValueError("Шрифт не поддерживает кириллицу. Выберите Segoe UI, Arial или другой установленный шрифт.")
    return font
