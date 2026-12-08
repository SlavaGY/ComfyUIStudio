from PySide6.QtWidgets import QInputDialog, QMessageBox

from comfyui_studio.launcher.core.config import build_extra_launch_args
from comfyui_studio.launcher.core.config_store import ConfigStore
from comfyui_studio.launcher.core.launch_profiles import PROFILES_KEY, profile_problem
from comfyui_studio.launcher.ui.settings.comfyui_page import ComfyUISettingsPage


def test_legacy_config_is_saved_as_main_profile_with_the_same_launch_args():
    persisted = []
    original = {
        "root_path": "D:/ComfyUI",
        "script": "run_nvidia_gpu.bat",
        "port": 8189,
        "launch_args": {"lowvram": {"enabled": True}},
        "env_vars": {"MODEL_DIR": "D:/models"},
    }
    store = ConfigStore(initial=original, save=persisted.append)
    assert PROFILES_KEY not in store.cfg
    store.save()
    schema = persisted[0][PROFILES_KEY]
    profile = schema["profiles"][schema["active_id"]]
    assert schema["version"] == 1
    assert profile["name"] == "Основной"
    assert profile["script"] == original["script"]
    assert build_extra_launch_args(store.cfg) == build_extra_launch_args(original)


def test_switching_profile_does_not_change_the_running_snapshot():
    original = {"script": "run_nvidia.bat", "launch_args": {}, "port": 8188, "remote": {"enabled": True}}
    store = ConfigStore(initial=original, save=lambda _: None)
    store.save()
    running = store.cfg
    profiles = {
        "version": 1,
        "active_id": "cpu",
        "profiles": {
            **running[PROFILES_KEY]["profiles"],
            "cpu": {"name": "CPU", "script": "run_cpu.bat", "launch_args": {"cpu": {"enabled": True}}},
        },
    }
    store.update({PROFILES_KEY: profiles})
    assert running["script"] == "run_nvidia.bat"
    assert build_extra_launch_args(running) == ["--port 8188"]
    assert build_extra_launch_args(store.cfg) == ["--port 8188", "--cpu"]
    assert store.cfg["remote"] == {"enabled": True}


def test_invalid_profile_detects_unavailable_script_and_incompatible_arguments(tmp_path):
    profile = {"script": "run_nvidia.bat", "launch_args": {"cpu": {"enabled": True}, "highvram": {"enabled": True}}}
    assert "Скрипт профиля" in profile_problem(profile, tmp_path)
    (tmp_path / "run_nvidia.bat").touch()
    assert "CPU" in profile_problem(profile, tmp_path)


def test_profiles_widget_creates_copies_switches_and_requires_replacement(qtbot, tmp_path, monkeypatch):
    for name in ("run_nvidia.bat", "run_cpu.bat"):
        (tmp_path / name).touch()
    page = ComfyUISettingsPage({"root_path": str(tmp_path), "script": "run_nvidia.bat"})
    qtbot.addWidget(page)
    box = page.launch_profiles
    responses = iter([("GPU preset", True), ("CPU preset", True), ("CPU optimized", True)])
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: next(responses))
    previews = []

    def confirm(*args):
        previews.append(args[2])
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    box.copy_action.trigger()
    page.script_combo.setCurrentText("run_cpu.bat")
    page.arg_widgets["cpu"]["check"].setChecked(True)
    box.create_action.trigger()
    page.script_combo.setCurrentText("run_nvidia.bat")
    page.arg_widgets["cpu"]["check"].setChecked(False)
    page.set_editable(False)
    box._select(box.combo.findText("CPU preset"))
    assert "следующем запуске" in previews[-1]
    assert page.collect()["script"] == "run_cpu.bat"
    box.rename_action.trigger()
    assert box.combo.currentText() == "CPU optimized"
    key = box.data["active_id"]

    monkeypatch.setattr(QInputDialog, "getItem", lambda *_args, **_kwargs: ("", False))
    box.remove_action.trigger()
    assert box.data["active_id"] == key
    assert key in box.data["profiles"]

    monkeypatch.setattr(QInputDialog, "getItem", lambda *_args, **_kwargs: ("GPU preset", True))
    box.remove_action.trigger()
    assert key not in box.data["profiles"]
    assert page.collect()["script"] == "run_nvidia.bat"
