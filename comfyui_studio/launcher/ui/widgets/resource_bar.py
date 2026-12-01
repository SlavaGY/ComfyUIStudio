"""
Виджет-полоска с "чипами" CPU/RAM/GPU/VRAM/очередь.

Вынесено из comfyui_launcher.py (этап 1 дорожной карты).
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from ....studio_appearance import INTERFACE_THEMES, LEGACY
from ....themes.studio_style import palette_for_theme
from ...core.system_monitor import (
    NEUTRAL_CHIP_COLOR,
    QUEUE_ACTIVE_COLOR,
    QUEUE_IDLE_COLOR,
    format_eta_seconds,
    level_color,
)
from .studio_motion import ChipProgress


class ResourceBar(QWidget):
    """Цветные "чипы" CPU/RAM/GPU/VRAM/очередь — цвет отражает уровень
    нагрузки (зелёный/жёлтый/красный), а не тему оформления, чтобы это
    было заметно на любой теме."""

    def __init__(self, loc=None, parent=None):
        super().__init__(parent)
        self.loc = loc
        self._last_stats = {}
        self._mode = LEGACY
        self._motion = True
        self._palette = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.cpu_chip = self._make_chip()
        self.ram_chip = self._make_chip()
        self.gpu_chip = self._make_chip()
        self.vram_chip = self._make_chip()
        self.queue_chip = self._make_chip()

        for chip in (
            self.cpu_chip,
            self.ram_chip,
            self.gpu_chip,
            self.vram_chip,
            self.queue_chip,
        ):
            layout.addWidget(chip)
        self.progress = ChipProgress()
        self.progress.setObjectName("generationProgress")
        self.progress.hide()
        layout.addWidget(self.progress)
        layout.addStretch(1)

        self.retranslate_ui()

    def _make_chip(self):
        lbl = QLabel()
        lbl.setAlignment(Qt.AlignCenter)
        self._style_chip(lbl, NEUTRAL_CHIP_COLOR)
        return lbl

    def _style_chip(self, label, color):
        palette = self._palette
        if palette is None:
            style = f"background-color: {color}; color: #ffffff; border-radius: 9px; padding: 3px 10px;"
        else:
            ink = {
                NEUTRAL_CHIP_COLOR: palette.muted,
                level_color(60): "#ffd18e",
                level_color(85): "#ffa6a9",
            }.get(color, palette.accent)
            style = (
                f"background-color: {palette.panel}; color: {ink}; "
                f"border: 1px solid {palette.border}; border-radius: {palette.radius}px; "
                f"padding: 4px 8px; font-family: {palette.font};"
            )
        stylesheet = f"QLabel {{ {style} font-weight: 600; }}"
        if label.styleSheet() != stylesheet:
            label.setStyleSheet(stylesheet)

    def configure(self, mode, motion):
        if (mode, motion) == (self._mode, self._motion):
            return
        self._mode, self._motion = mode, motion
        self._palette = palette_for_theme(INTERFACE_THEMES.get(mode))
        if self._palette is None:
            self.layout().setContentsMargins(0, 0, 0, 0)
            self.progress.hide()
            self.progress.reset_sample()
        else:
            self.layout().setContentsMargins(10, 4, 10, 4)
            self.progress.setStyleSheet(
                "QProgressBar#generationProgress { background: transparent; border: 0; min-height: 40px; "
                f"font-family: {self._palette.font}; }}"
            )
            self.progress.configure(mode, motion)
        self.update_stats(self._last_stats)

    def update_stats(self, stats: dict):
        self._last_stats = stats
        if "cpu_percent" in stats:
            v = stats["cpu_percent"]
            self.cpu_chip.setText(f"CPU {v:.0f}%")
            self._style_chip(self.cpu_chip, level_color(v))
        else:
            self.cpu_chip.setText(f"CPU: {self._tr('н/д')}")
            self._style_chip(self.cpu_chip, NEUTRAL_CHIP_COLOR)

        if "ram_percent" in stats:
            v = stats["ram_percent"]
            gb = self._tr("ГБ")
            self.ram_chip.setText(
                f"RAM {v:.0f}% ({stats['ram_used_gb']:.1f}/{stats['ram_total_gb']:.1f} {gb})"
            )
            self._style_chip(self.ram_chip, level_color(v))
        else:
            self.ram_chip.setText(f"RAM: {self._tr('н/д')}")
            self._style_chip(self.ram_chip, NEUTRAL_CHIP_COLOR)

        if stats.get("gpu_available"):
            self.gpu_chip.setText(f"GPU {stats['gpu_util']}%")
            self._style_chip(self.gpu_chip, level_color(stats["gpu_util"]))
            gb = self._tr("ГБ")
            self.vram_chip.setText(
                f"{stats['gpu_temp']}°C · VRAM "
                f"{stats['gpu_mem_used_gb']:.1f}/{stats['gpu_mem_total_gb']:.1f} {gb}"
            )
            self._style_chip(
                self.vram_chip, level_color(stats["gpu_temp"], warn=70, crit=84)
            )
        else:
            self.gpu_chip.setText(f"GPU: {self._tr('н/д')}")
            self._style_chip(self.gpu_chip, NEUTRAL_CHIP_COLOR)
            self.vram_chip.setText(f"VRAM: {self._tr('н/д')}")
            self._style_chip(self.vram_chip, NEUTRAL_CHIP_COLOR)

        if "queue_pending" in stats:
            running, pending = stats["queue_running"], stats["queue_pending"]
            queue_name = "Очередь ComfyUI" if self._palette else "Очередь"
            text = f"{self._tr(queue_name)} {running}/{pending}"
            if "queue_completed_session" in stats:
                text += f" · {self._tr('Готово')} {stats['queue_completed_session']}"
            active = (running + pending) > 0
            if active and "queue_eta_seconds" in stats:
                eta = format_eta_seconds(stats['queue_eta_seconds'], tr=self._tr)
                text += f" · ETA {eta}"
            self.queue_chip.setText(text)
            self._style_chip(
                self.queue_chip, QUEUE_ACTIVE_COLOR if active else QUEUE_IDLE_COLOR
            )
        else:
            self.queue_chip.setText(self._tr("ComfyUI не запущен"))
            self._style_chip(self.queue_chip, NEUTRAL_CHIP_COLOR)

        if self._palette is not None:
            self.progress.update_stats(stats)

    def _tr(self, text):
        return self.loc.tr(text) if self.loc is not None else text

    def retranslate_ui(self):
        self.progress.setAccessibleName(self._tr("Шаги ComfyUI"))
        self.progress.setFormat(f"{self._tr('Шаги')} %v / %m")
        self.update_stats(self._last_stats)


# --------------------------------------------------------------------------
# Небольшая панель лога, переиспользуемая на странице настроек
# --------------------------------------------------------------------------


