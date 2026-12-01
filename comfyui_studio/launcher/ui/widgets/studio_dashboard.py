"""Layout and styling for the Studio's two modern launcher views."""

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ....studio_appearance import BLACK_TERMINAL, GLASS_CITY, UI_ASSETS
from ....themes.studio_style import studio_stylesheet
from .pc_status import PcStatusPanel
from .studio_motion import Radar


class DashboardBanner(QWidget):
    def __init__(self):
        super().__init__()
        self.city = QPixmap(str(UI_ASSETS / "city.png"))
        self.mode = GLASS_CITY
        self.pulse = None

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = self.rect()
        if self.mode == GLASS_CITY:
            painter.fillRect(rect, QColor("#203a50"))
            if rect.width() and not self.city.isNull():
                source_height = max(1, self.city.width() * rect.height() // rect.width())
                source_height = min(source_height, self.city.height())
                top = (self.city.height() - source_height) * 3 // 5
                painter.drawPixmap(rect, self.city, QRect(0, top, self.city.width(), source_height))
            shade = QLinearGradient(0, 0, rect.width(), 0)
            shade.setColorAt(0.0, QColor("#0b1928"))
            shade.setColorAt(0.5, QColor(11, 25, 40, 145))
            shade.setColorAt(1.0, QColor(11, 25, 40, 28))
            painter.fillRect(rect, shade)
        else:
            painter.fillRect(rect, QColor("#111818"))
        if self.pulse is not None:
            color = QColor("#82f4f1" if self.mode == GLASS_CITY else "#a5e3cc")
            painter.fillRect(0, rect.height() - 2, rect.width(), 1, QColor("#43646b"))
            painter.fillRect(self.pulse * rect.width() // 100, rect.height() - 3, 20, 3, color)


class StudioDashboard(QWidget):
    def __init__(self, loc=None):
        super().__init__()
        self.setObjectName("studioDashboard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.loc = loc
        self.mode = GLASS_CITY
        self.motion = True
        self.starting = False
        self.banner = DashboardBanner()
        heading = QVBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("dashboardTitle")
        self.status = QLabel()
        self.status.setObjectName("dashboardStatus")
        heading.addWidget(self.title)
        heading.addWidget(self.status)
        self.header = QHBoxLayout(self.banner)
        self.header.setContentsMargins(16, 8, 12, 8)
        self.header.addLayout(heading)
        self.radar = Radar()
        self.radar.hide()
        self.header.addWidget(self.radar)
        self.header.addStretch(1)

        self.left = QVBoxLayout()
        self.right = QVBoxLayout()
        self.left.setSpacing(8)
        self.right.setSpacing(8)
        self.pc_status = PcStatusPanel(loc)

        grid = QGridLayout(self)
        grid.setContentsMargins(12, 12, 12, 10)
        grid.setSpacing(12)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        grid.addWidget(self.banner, 0, 0, 1, 2)
        grid.addLayout(self.left, 1, 0)
        grid.addLayout(self.right, 1, 1)
        grid.setRowStretch(1, 1)

        self.timer = QTimer(self, interval=32)
        self.timer.timeout.connect(self._tick)
        self.stats = {}
        self.retranslate_ui()

    def _tr(self, text):
        return self.loc.tr(text) if self.loc is not None else text

    def arrange(self, mode, sections):
        self.mode = mode
        self.banner.mode = mode
        self.radar.mode = mode
        self.banner.setMinimumHeight(118 if mode == GLASS_CITY else 64)
        self.setStyleSheet(studio_stylesheet(mode))
        self.header.addLayout(sections["settings"])
        for name in ("comfy", "rvc", "lm", "web_apps"):
            self.left.addWidget(sections[name])
        self.left.addLayout(sections["launch"])
        for name in ("progress", "notice"):
            self.left.addWidget(sections[name])
        if mode == GLASS_CITY:
            self.left.addWidget(sections["tools"])
            self.left.addStretch()
            self.right.addWidget(self.pc_status)
            self.right.addWidget(sections["log"], 1)
        else:
            self.left.insertWidget(0, sections["log"], 1)
            self.right.addWidget(self.pc_status)
            self.right.addWidget(sections["tools"])
            self.right.addStretch()
        self.configure(self.motion, self.starting)
        self.retranslate_ui()
        self.banner.update()

    def clear(self):
        for layout, fixed in ((self.header, 3), (self.left, 0), (self.right, 0)):
            while layout.count() > fixed:
                layout.takeAt(fixed)

    def configure(self, motion, starting):
        self.motion = motion
        self.starting = starting
        self.radar.setVisible(starting)
        self.pc_status.configure(self.mode, motion)
        self._update_status()
        if self.isVisible() and motion and starting:
            if not self.timer.isActive():
                self.banner.pulse = 0
                self.timer.start()
        else:
            self.timer.stop()
            self.banner.pulse = None
            self.banner.update()
            self.radar.phase = 0
            self.radar.update()

    def _tick(self):
        self.banner.pulse = (self.banner.pulse + 2) % 100
        self.banner.update()
        self.radar.phase = self.banner.pulse
        self.radar.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.configure(self.motion, self.starting)

    def hideEvent(self, event):
        self.timer.stop()
        self.banner.pulse = None
        super().hideEvent(event)

    def _update_status(self):
        if self.starting:
            text = "Запуск инструмента"
        elif "queue_running" in self.stats:
            text = "ComfyUI на связи"
        else:
            text = "Рабочая станция"
        self.status.setText(self._tr(text))

    def update_stats(self, stats):
        self.stats = stats
        self.pc_status.update_stats(stats)
        self._update_status()

    def retranslate_ui(self):
        self.title.setText(
            self._tr("Терминал Studio") if self.mode == BLACK_TERMINAL else "ComfyUI Studio"
        )
        self.pc_status.retranslate_ui()
        self._update_status()
