"""Drawing and state transitions for the launcher status effects."""

import math

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QConicalGradient, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QWidget

from ....studio_appearance import GLASS_CITY, INTERFACE_THEMES
from ....themes.studio_style import palette_for_theme


class BrowserLoadingScreen(QWidget):
    """The web tools' diamond and spinner while WebEngine loads their first page."""

    def __init__(self):
        super().__init__()
        self._palette = palette_for_theme(INTERFACE_THEMES[GLASS_CITY])
        self._motion = True
        self._angle = 0.0
        self._spin = QVariantAnimation(
            self, startValue=0.0, endValue=360.0, duration=900, loopCount=-1
        )
        self._spin.valueChanged.connect(self._set_angle)

    def set_caption(self, text):
        self.setAccessibleName(text)
        self.update()

    def configure(self, mode, motion):
        self._palette = palette_for_theme(INTERFACE_THEMES[mode])
        self._motion = motion
        self._sync_spin()
        self.update()

    def _ring(self):
        return QRectF(self.width() / 2 - 12, self.height() / 2 - 12, 24, 24)

    def _set_angle(self, angle):
        self._angle = angle
        self.update(self._ring().adjusted(-2, -2, 2, 2).toAlignedRect())

    def _sync_spin(self):
        if self._motion and self.isVisible():
            if self._spin.state() != QVariantAnimation.State.Running:
                self._spin.start()
        else:
            self._spin.stop()
            self._set_angle(0)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_spin()

    def hideEvent(self, event):
        self._spin.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        palette = self._palette
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor(palette.background))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor(palette.accent)
        x, y = self.width() / 2, self.height() / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawPolygon(QPolygonF([
            QPointF(x, y - 47), QPointF(x + 10, y - 37),
            QPointF(x, y - 27), QPointF(x - 10, y - 37),
        ]))

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(palette.border), 2.5))
        painter.drawEllipse(self._ring())
        painter.setPen(QPen(accent, 2.5))
        painter.drawArc(self._ring(), round((135 - self._angle) * 16), -90 * 16)

        font = QFont(palette.font.strip('"'))
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(palette.muted))
        painter.drawText(QRectF(0, y + 26, self.width(), 20), Qt.AlignmentFlag.AlignCenter, self.accessibleName())


class Radar(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(52, 52)
        self.mode = GLASS_CITY
        self.phase = 0

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(26, 26)
        bounds = QRectF(3, 3, 46, 46)
        accent = QColor(palette_for_theme(INTERFACE_THEMES[self.mode]).accent)
        sweep = QConicalGradient(center, 90 - self.phase * 3.6)
        tint = QColor(accent)
        tint.setAlpha(110)
        sweep.setColorAt(0, tint)
        sweep.setColorAt(0.20, QColor("transparent"))
        sweep.setColorAt(1, QColor("transparent"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(sweep)
        painter.drawEllipse(bounds)

        accent.setAlpha(94)
        painter.setPen(QPen(accent, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for radius in (8, 15, 23):
            painter.drawEllipse(center, radius, radius)
        painter.drawLine(QPointF(3, 26), QPointF(49, 26))
        painter.drawLine(QPointF(26, 3), QPointF(26, 49))

        accent.setAlpha(230)
        angle = math.radians(self.phase * 3.6 - 90)
        painter.setPen(QPen(accent, 1.5))
        painter.drawLine(center, center + QPointF(math.cos(angle) * 22, math.sin(angle) * 22))


class ChipProgress(QProgressBar):
    """Keep the original range and accessibility of a progress bar."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(40)
        self.mode = GLASS_CITY
        self.motion = True
        self._sample = None
        self._fill = 0.0
        self._animation = QVariantAnimation(self, duration=230)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._set_fill)

    def _set_fill(self, value):
        self._fill = value
        self.update()

    def configure(self, mode, motion):
        self.mode = mode
        self.motion = motion
        if not motion and self._sample is not None:
            self._animation.stop()
            self._set_fill(self.value() / self.maximum())
        self.update()

    def sizeHint(self):
        label = self.format().replace("%v", "0000").replace("%m", "0000")
        return QSize(91 + self.fontMetrics().horizontalAdvance(label) + 4, 40)

    def minimumSizeHint(self):
        return self.sizeHint()

    def update_stats(self, stats):
        step, total = stats.get("queue_step"), stats.get("queue_total_steps")
        known = bool(stats.get("queue_running") and step is not None and total and total > 0)
        self.setVisible(known)
        if known:
            self.set_sample(step, total)
        else:
            self.reset_sample()

    def set_sample(self, step, total):
        step = max(0, min(step, total))
        sample = step, total
        if sample == self._sample:
            return
        previous = self._sample
        self._sample = sample
        self._animation.stop()
        self.setRange(0, total)
        self.setValue(step)
        target = step / total
        if self.motion and self.isVisible() and (
            previous is None or (previous[1] == total and previous[0] <= step)
        ) and self._fill != target:
            self._animation.setStartValue(self._fill)
            self._animation.setEndValue(target)
            self._animation.start()
        else:
            self._set_fill(target)

    def reset_sample(self):
        if self._sample is not None:
            self._sample = None
            self._animation.stop()
            self._set_fill(0.0)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = palette_for_theme(INTERFACE_THEMES[self.mode])
        accent = QColor(palette.accent)
        mid = self.height() / 2
        chip = QRectF(7, mid - 12, 72, 24)
        pins = QColor(accent)
        pins.setAlpha(145)
        painter.setPen(QPen(pins, 1.4))
        for index in range(6):
            x = 14 + index * 11
            painter.drawLine(QPointF(x, chip.top() - 4), QPointF(x, chip.top()))
            painter.drawLine(QPointF(x, chip.bottom()), QPointF(x, chip.bottom() + 4))

        painter.setPen(QPen(accent, 1))
        painter.setBrush(QColor(palette.background))
        painter.drawRoundedRect(chip, 4, 4)
        inner = chip.adjusted(3, 3, -3, -3)
        inner.setWidth(inner.width() * self._fill)
        accent.setAlpha(100)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawRoundedRect(inner, 2, 2)

        painter.setPen(QColor(palette.text))
        percent = math.floor(100 * max(0, self.value()) / self.maximum() + 0.5)
        painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, f"{percent}%")
        painter.drawText(
            QRectF(91, 0, max(0, self.width() - 91), self.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self.text(),
        )


class Diagnostics(QWidget):
    labels = ("Монитор ПК", "ComfyUI", "История очереди")

    def __init__(self, translate):
        super().__init__()
        self._tr = translate
        self._ready = (False, False, False)
        self.mode = GLASS_CITY
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.checks = [QLabel() for _ in self.labels]
        self._pulses = []
        for check in self.checks:
            layout.addWidget(check)
            pulse = QTimer(self, singleShot=True, interval=620)
            pulse.timeout.connect(self.refresh)
            self._pulses.append(pulse)
        layout.addStretch(1)
        self.refresh()

    def update_checks(self, ready, motion):
        for current, previous, pulse in zip(ready, self._ready, self._pulses):
            if not (motion and current):
                pulse.stop()
            elif not previous and self.isVisible():
                pulse.start()
        self._ready = ready
        self.refresh()

    def refresh(self):
        palette = palette_for_theme(INTERFACE_THEMES[self.mode])
        for title, check, ready, pulse in zip(self.labels, self.checks, self._ready, self._pulses):
            label = self._tr(title)
            check.setText(f"{'✓' if ready else '○'} {label}")
            state = self._tr("Готово") if ready else self._tr("н/д")
            check.setAccessibleName(f"{label} · {state}")
            color = palette.accent if ready else palette.muted
            background = palette.selected if pulse.isActive() else "transparent"
            check.setStyleSheet(f"QLabel {{color: {color}; background: {background}; padding: 2px;}}")
