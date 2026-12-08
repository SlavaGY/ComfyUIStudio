"""ComfyUI launch profile controls used by the settings page."""

import uuid

from PySide6.QtCore import QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ...core.config import build_extra_launch_args
from ...core.launch_profiles import (
    DEFAULT_PROFILE_ID,
    PROFILES_KEY,
    launch_values,
    profile_problem,
    read_profiles,
)


class LaunchProfilesBox(QGroupBox):
    changed = Signal()
    load_values = Signal(dict)

    def __init__(self, config, translate, get_values, get_root, parent=None):
        super().__init__(parent)
        self.tr_text = translate
        self.get_values = get_values
        self.get_root = get_root
        self.data = read_profiles(config)
        self.running = False
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.combo = QComboBox()
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(10)
        self.combo.setMaximumWidth(215)
        self.combo.activated.connect(self._select)
        row.addWidget(self.combo, 1)
        self.manage_btn = QPushButton()
        menu = QMenu(self.manage_btn)
        self.create_action = menu.addAction("", lambda: self._add(self.get_values()))
        self.copy_action = menu.addAction("", lambda: self._add(launch_values(self._active_profile())))
        self.rename_action = menu.addAction("", self._rename)
        self.remove_action = menu.addAction("", self._remove)
        self.manage_btn.setMenu(menu)
        row.addWidget(self.manage_btn)
        row.addStretch()
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setObjectName("mutedLabel")
        layout.addWidget(self.hint)
        self.retranslate()

    def _active_profile(self):
        return self.data["profiles"][self.data["active_id"]]

    def _display_name(self, key, profile):
        name = profile["name"]
        return self.tr_text(name) if key == DEFAULT_PROFILE_ID and name == "Основной" else name

    def _refresh_combo(self):
        with QSignalBlocker(self.combo):
            self.combo.clear()
            for key, profile in self.data["profiles"].items():
                self.combo.addItem(self._display_name(key, profile), key)
            self.combo.setCurrentIndex(self.combo.findData(self.data["active_id"]))
        self.remove_action.setEnabled(self.combo.count() > 1)

    def values(self):
        self._active_profile().update(launch_values(self.get_values()))
        return read_profiles({PROFILES_KEY: self.data})

    def _ask_name(self, title, initial="", current_id=None):
        tr = self.tr_text
        name, ok = QInputDialog.getText(self, tr(title), tr("Имя профиля"), text=initial)
        name = name.strip()
        if not ok or not name:
            return ""
        if any(
            name.casefold() == self._display_name(key, profile).casefold() and key != current_id
            for key, profile in self.data["profiles"].items()
        ):
            QMessageBox.warning(self, tr(title), tr("Профиль с таким именем уже существует."))
            return ""
        return name

    def _add(self, values):
        name = self._ask_name("Новый профиль")
        if name:
            self.data["profiles"][uuid.uuid4().hex] = {"name": name, **values}
            self._refresh_combo()
            self.changed.emit()

    def _rename(self):
        key = self.data["active_id"]
        profile = self._active_profile()
        name = self._ask_name("Переименовать профиль", self._display_name(key, profile), key)
        if name:
            profile["name"] = name
            self._refresh_combo()
            self.changed.emit()

    def _select(self, index):
        key = self.combo.itemData(index)
        if key != self.data["active_id"]:
            self._apply(key)
        self._refresh_combo()

    def _apply(self, key):
        tr = self.tr_text
        current = self.get_values()
        profile = self.data["profiles"][key]
        problem = profile_problem(profile, self.get_root())
        if problem:
            QMessageBox.warning(self, tr("Применить профиль"), tr(problem))
            return False
        preview = tr("Скрипт: {} → {}\nАргументы: {} → {}").format(
            current["script"] or "—", profile["script"],
            " ".join(build_extra_launch_args(current)) or "—",
            " ".join(build_extra_launch_args(profile)) or "—",
        )
        if self.running:
            preview += "\n\n" + tr("Профиль применится при следующем запуске ComfyUI.")
        if QMessageBox.question(
            self, tr("Применить профиль"), preview, QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return False
        self._active_profile().update(launch_values(current))
        self.data["active_id"] = key
        self.load_values.emit(launch_values(profile))
        self.changed.emit()
        return True

    def _remove(self):
        deleted = self.data["active_id"]
        choices = {
            self._display_name(key, profile): key for key, profile in self.data["profiles"].items() if key != deleted
        }
        tr = self.tr_text
        name, ok = QInputDialog.getItem(
            self, tr("Удалить профиль"), tr("Выберите профиль на замену"), list(choices), editable=False,
        )
        if ok and self._apply(choices[name]):
            del self.data["profiles"][deleted]
            self._refresh_combo()
            self.changed.emit()

    def set_running(self, running):
        self.running = running
        self.hint.setVisible(running)

    def retranslate(self):
        tr = self.tr_text
        self.setTitle(tr("Профили запуска ComfyUI"))
        self.manage_btn.setText(tr("Управление профилями"))
        self.create_action.setText(tr("Из текущих настроек"))
        self.copy_action.setText(tr("Копировать профиль"))
        self.rename_action.setText(tr("Переименовать профиль"))
        self.remove_action.setText(tr("Удалить профиль"))
        self.hint.setText(tr("Профиль применится при следующем запуске ComfyUI."))
        self.hint.setVisible(self.running)
        self._refresh_combo()
