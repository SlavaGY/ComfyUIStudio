"""Live status panel for both modern desktop interfaces."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QGridLayout, QGroupBox, QLabel, QVBoxLayout

from ....studio_appearance import BLACK_TERMINAL
from ...core.system_monitor import format_eta_seconds, level_color
from .studio_motion import ChipProgress, Diagnostics


class PcStatusPanel(QGroupBox):
    def __init__(self, loc=None):
        super().__init__()
        self.setObjectName("pcStatus")
        self.loc = loc
        self.stats = {}
        self.mode = None
        self.motion = True
        self._completed = None

        layout = QVBoxLayout(self)
        self.diagnostics = Diagnostics(self._tr)
        layout.addWidget(self.diagnostics)
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.fields = {}
        for index, text in enumerate(
            (
                "CPU",
                "RAM",
                "Видеокарта",
                "Нагрузка GPU",
                "Температура GPU",
                "VRAM",
                "Выполняется",
                "Ожидает",
                "Готово за сессию",
                "Осталось (ETA)",
            )
        ):
            title, value = QLabel(), QLabel()
            title.setObjectName("metricName")
            value.setWordWrap(True)
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(title, index, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(value, index, 1)
            self.fields[text] = title, value
        layout.addLayout(grid)

        self.progress = ChipProgress()
        self.progress.setObjectName("generationProgress")
        self.progress.hide()
        layout.addWidget(self.progress)
        self._highlight_timer = QTimer(self, singleShot=True, interval=900)
        self._highlight_timer.timeout.connect(self.refresh)
        self.retranslate_ui()

    def _tr(self, text):
        return self.loc.tr(text) if self.loc is not None else text

    def configure(self, mode, motion):
        self.mode = mode
        self.motion = motion
        self.progress.configure(mode, motion)
        self.diagnostics.mode = mode
        self._refresh_diagnostics()
        if not motion:
            self._highlight_timer.stop()
        self.refresh()

    def retranslate_ui(self):
        self.setTitle(self._tr("Состояние ПК"))
        for text, (label, _value) in self.fields.items():
            label.setText(self._tr(text))
        self.progress.setAccessibleName(self._tr("Шаги"))
        self.progress.setFormat(f"{self._tr('Шаги')} %v / %m")
        self.diagnostics.refresh()
        self.refresh()

    def update_stats(self, stats):
        completed = stats.get("queue_completed_session")
        if (
            self.motion
            and completed is not None
            and self._completed is not None
            and completed > self._completed
        ):
            self._highlight_timer.start()
        self._completed = completed
        self.stats = stats
        self._refresh_diagnostics()
        self.refresh()

    def _refresh_diagnostics(self):
        self.diagnostics.update_checks(
            (
                bool(self.stats),
                "queue_running" in self.stats,
                self.stats.get("queue_history_available") is True,
            ),
            self.motion,
        )

    def refresh(self):
        stats = self.stats
        no_data = self._tr("н/д")
        ram = stats.get("ram_percent")
        gpu = stats.get("gpu_available")
        temperature = stats.get("gpu_temp")
        running = stats.get("queue_running")
        pending = stats.get("queue_pending")
        gb = self._tr("ГБ")

        def percent(value):
            return f"{value:.0f}%" if value is not None else no_data

        def memory(used, total):
            return (
                f"{used:.1f} / {total:.1f} {gb}"
                if used is not None and total is not None
                else no_data
            )

        ram_usage = memory(stats.get("ram_used_gb"), stats.get("ram_total_gb"))
        values = {
            "CPU": percent(stats.get("cpu_percent")),
            "RAM": f"{percent(ram)} · {ram_usage}" if ram is not None else ram_usage,
            "Видеокарта": stats.get("gpu_name") or no_data,
            "Нагрузка GPU": percent(stats.get("gpu_util")),
            "Температура GPU": f"{temperature} °C" if temperature is not None else no_data,
            "VRAM": memory(stats.get("gpu_mem_used_gb"), stats.get("gpu_mem_total_gb")),
            "Выполняется": running,
            "Ожидает": pending,
            "Готово за сессию": stats.get("queue_completed_session"),
            "Осталось (ETA)": (
                format_eta_seconds(stats.get("queue_eta_seconds"), self._tr)
                if (running or 0) + (pending or 0) > 0
                else "—"
            ),
        }
        colors = {
            "CPU": level_color(stats.get("cpu_percent")),
            "RAM": level_color(ram),
            "Нагрузка GPU": level_color(stats.get("gpu_util")),
            "Температура GPU": level_color(stats.get("gpu_temp"), warn=70, crit=84),
        }
        if self._highlight_timer.isActive():
            colors["Готово за сессию"] = "#a5e3cc"
        for key, (_, value) in self.fields.items():
            entry = values[key]
            value.setText(str(entry) if entry is not None else no_data)
            color = colors.get(key)
            value.setStyleSheet(f"color: {color};" if color and color != "#5b6472" else "")

        self.progress.update_stats(stats)

        # The terminal keeps the operational status next to the log.
        for key in ("Видеокарта", "Нагрузка GPU", "Температура GPU"):
            for widget in self.fields[key]:
                widget.setVisible(self.mode != BLACK_TERMINAL or bool(gpu))
