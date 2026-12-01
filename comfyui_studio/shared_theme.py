"""
shared_theme.py
================
Общее хранилище выбранной темы оформления для всех приложений комплекта
(ComfyUI Launcher, Character/Prompt Builder Config Editor, PromptVault).

Раньше каждое приложение хранило тему только в своих собственных
QSettings (отдельный раздел реестра на приложение), поэтому смена темы
в одном инструменте никак не влияла на остальные. Этот модуль добавляет
общий файл %APPDATA%\\ComfyUIStudio\\theme.json (вне зависимости от того,
через какое приложение тема была выбрана), который читается при старте
и перезаписывается при каждом переключении темы — так все три
приложения сходятся к одной и той же теме.

Новые интерфейсы берутся из config.json лаунчера и имеют приоритет над
классической палитрой. SharedThemeWatcher следит за обоими файлами,
чтобы открытые приложения подхватывали выбор без перезапуска.

Модуль сознательно не зависит от Qt в своей "файловой" части (read/write
работают из любого кода), а Qt-зависимая часть (SharedThemeWatcher)
изолирована и просто не создаётся, если PySide6 недоступен.
"""
import json
import logging
import os

from . import app_paths
from .jsonfile import atomic_write_json, load_json_or_default
from .studio_appearance import INTERFACE_THEMES, interface_mode

SHARED_DIR = app_paths.studio_data_dir()
SHARED_THEME_PATH = os.path.join(SHARED_DIR, "theme.json")
LAUNCHER_CONFIG_PATH = os.path.join(app_paths.launcher_data_dir(), "config.json")

log = logging.getLogger("comfyui_studio.shared_theme")


def read_shared_theme():
    """Возвращает имя темы из общего файла, либо None, если файла
    нет, он повреждён или недоступен.

    Отсутствие файла — штатная ситуация (первый запуск), о ней не пишем.
    Повреждённый файл (не JSON, не UTF-8, не объект) логируем
    предупреждением и ведём себя как при отсутствии файла."""
    try:
        with open(SHARED_THEME_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        # ValueError — это и json.JSONDecodeError, и UnicodeDecodeError
        log.warning("Не удалось прочитать общий файл темы %s: %s", SHARED_THEME_PATH, e)
        return None

    # JSON валиден, но корнем может быть список/число — это тоже «повреждён»
    if not isinstance(data, dict):
        log.warning("Общий файл темы %s: ожидался JSON-объект", SHARED_THEME_PATH)
        return None
    name = data.get("theme")
    return name if isinstance(name, str) and name else None


def write_shared_theme(theme_name):
    """Сохраняет имя темы в общий файл, чтобы её подхватили остальные
    приложения комплекта. Ошибки записи (например, нет прав на APPDATA)
    намеренно проглатываются — синхронизация темы не должна ронять
    приложение или мешать её локальному применению."""
    try:
        atomic_write_json(SHARED_THEME_PATH, {"theme": theme_name})
    except OSError as e:
        log.warning("Не удалось записать общий файл темы %s: %s", SHARED_THEME_PATH, e)


def read_interface_mode():
    config = load_json_or_default(LAUNCHER_CONFIG_PATH, {})
    return interface_mode(config.get("studio_interface"))


def read_studio_motion():
    return load_json_or_default(LAUNCHER_CONFIG_PATH, {}).get("studio_motion") is not False


def read_interface_theme():
    return INTERFACE_THEMES.get(read_interface_mode())


def read_effective_theme():
    return read_interface_theme() or read_shared_theme()


def read_appearance():
    config = load_json_or_default(LAUNCHER_CONFIG_PATH, {})
    mode = interface_mode(config.get("studio_interface"))
    return {
        "interface": mode,
        "theme": INTERFACE_THEMES.get(mode) or read_shared_theme(),
        "motion": config.get("studio_motion") is not False,
    }


try:
    from PySide6.QtCore import QFileSystemWatcher, QObject, Signal
except ImportError:  # pragma: no cover - модуль остаётся полезен и без Qt
    QFileSystemWatcher = None  # type: ignore[misc, assignment]
    QObject = object  # type: ignore[misc, assignment]
    Signal = None  # type: ignore[misc, assignment]


if QFileSystemWatcher is not None:

    class SharedThemeWatcher(QObject):
        """Следит за общим файлом темы и уведомляет (сигналом
        theme_changed), когда тема была изменена ДРУГИМ процессом
        комплекта, пока текущее приложение уже открыто — живая
        синхронизация темы между всеми запущенными окнами, а не только
        "на старте" каждого приложения.

        QFileSystemWatcher умеет терять слежение за конкретным файлом,
        если тот был пересоздан (некоторые редакторы и ФС так делают при
        записи) — поэтому вдобавок следим за папкой и переустанавливаем
        слежение за файлом при необходимости.
        """

        theme_changed = Signal(str)

        def __init__(self, parent=None):
            super().__init__(parent)
            self._watcher = QFileSystemWatcher(self)
            self._last_theme = read_effective_theme()
            self._paths = (SHARED_THEME_PATH, LAUNCHER_CONFIG_PATH)
            try:
                for directory in dict.fromkeys(os.path.dirname(path) for path in self._paths):
                    os.makedirs(directory, exist_ok=True)
                    self._watcher.addPath(directory)
                self._watch_files()
            except OSError as e:
                log.warning("Не удалось начать слежение за %s: %s", SHARED_DIR, e)
            self._watcher.directoryChanged.connect(self._on_changed)
            self._watcher.fileChanged.connect(self._on_changed)

        def _on_changed(self, _path):
            try:
                self._watch_files()
            except RuntimeError:
                # C++-объект QFileSystemWatcher уже удалён (сигнал пришёл
                # при завершении приложения) — слежение больше не нужно
                return

            theme = read_effective_theme()
            if not theme and self._last_theme not in INTERFACE_THEMES.values():
                return
            if theme != self._last_theme:
                self._last_theme = theme
                self.theme_changed.emit(theme or "")

        def _watch_files(self):
            watched = self._watcher.files()
            for path in self._paths:
                if os.path.isfile(path) and path not in watched:
                    self._watcher.addPath(path)

        def mark_applied(self, theme_name):
            """Отметить тему как уже применённую этим же процессом —
            вызывается ThemeManager'ом сразу после apply_theme(), чтобы
            собственная запись в общий файл не была принята за внешнее
            изменение и не привела к повторному, избыточному применению."""
            self._last_theme = theme_name
