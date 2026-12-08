from copy import deepcopy
from types import SimpleNamespace

from comfyui_studio.i18n import LocalizationManager
from comfyui_studio.launcher.core import diagnostics
from comfyui_studio.launcher.core.config_store import ConfigStore
from comfyui_studio.launcher.core.constants import DEFAULT_CONFIG
from comfyui_studio.launcher.core.launch_mode import IEDITOR
from comfyui_studio.launcher.ui.settings import diagnostics_page
from comfyui_studio.launcher.ui.settings.app_settings_dialog import AppSettingsDialog
from comfyui_studio.studio_appearance import BLACK_TERMINAL, GLASS_CITY, LEGACY
from comfyui_studio.themes.theme_manager import ThemeManager


def test_unavailable_comfy_busy_port_and_missing_model_have_distinct_reasons(monkeypatch):
    occupied = False
    observed_ports = []

    class ComfyStatus:
        def __init__(self, port, timeout):
            observed_ports.append(port)

        def get_system_stats(self):
            return None

    class ModelOptions:
        def __init__(self, host, port, timeout):
            observed_ports.append(port)

        def get_combo_options(self, node, field):
            key = {"unet_name": "model", "clip_name": "text_encoder"}.get(field)
            return [defaults[key]] if key else []

    defaults = diagnostics.editor_workflow.defaults()
    monkeypatch.setattr(diagnostics, "ComfyAPIClient", ComfyStatus)
    monkeypatch.setattr(diagnostics, "ComfyClient", ModelOptions)
    monkeypatch.setattr(diagnostics, "is_port_in_use", lambda port, timeout: occupied)
    probes = {spec.key: spec for spec in diagnostics.build_diagnostic_probes({"port": 8188}, IEDITOR, 8190)}

    unavailable = probes["comfy"].run()
    occupied = True
    busy = probes["comfy"].run()
    missing_vae = probes["models"].run()
    assert unavailable.reason == "Служба недоступна на порту {}."
    assert busy.reason == "Порт {} занят, ожидаемая служба не отвечает."
    assert missing_vae.details == ("VAE",)
    assert missing_vae.action == "models"
    assert observed_ports == [8190, 8190, 8190]


def test_portable_and_script_checks_use_configured_root_without_reporting_paths(tmp_path):
    root = tmp_path / "private-installation"
    (root / "ComfyUI").mkdir(parents=True)
    (root / "ComfyUI" / "main.py").touch()
    (root / "python_embeded").mkdir()
    (root / "python_embeded" / "python.exe").touch()
    (root / "run_cpu.bat").touch()
    probes = {spec.key: spec for spec in diagnostics.build_diagnostic_probes({
        "root_path": str(root), "script": "run_cpu.bat",
    }, IEDITOR)}
    assert probes["portable"].run().state == "Доступно"
    assert probes["script"].run().state == "Доступно"
    (root / "run_cpu.bat").unlink()
    for key in ("portable", "script"):
        result = probes[key].run()
        assert result.state == "Требует внимания"
        assert "private-installation" not in result.reason


def test_hung_check_does_not_hide_other_results_or_leak_details(qtbot, monkeypatch):
    scheduled = []

    def refused():
        raise OSError(r"C:\Users\Private\prompt.txt token=my-private-token API_KEY=hidden")

    checks = [
        diagnostics.DiagnosticProbe("stalled", "Remote", lambda: None, timeout_ms=40),
        diagnostics.DiagnosticProbe("ready", "ComfyUI", lambda: diagnostics.DiagnosticResult("Доступно", "Служба отвечает на порту {}.", (8188,))),
        diagnostics.DiagnosticProbe("failed", "IEditor", refused),
    ]
    monkeypatch.setattr(diagnostics_page, "build_diagnostic_probes", lambda *_args: checks)
    config = ConfigStore(initial={}, save=lambda _cfg: None)
    page = diagnostics_page.DiagnosticsSettingsPage(config, IEDITOR, spawn=scheduled.append)
    qtbot.addWidget(page)
    page.refresh()
    scheduled[1]()
    scheduled[2]()
    assert "ComfyUI · Доступно · Служба отвечает на порту 8188." in page.report()
    qtbot.waitUntil(lambda: "Remote · Таймаут" in page.report())
    scheduled[0]()
    assert "Remote · Таймаут" in page.report()
    assert "IEditor · Требует внимания · Не удалось завершить проверку." in page.report()
    assert "Private" not in page.report()
    assert "my-private-token" not in page.report()
    assert "API_KEY" not in page.report()


def test_workflow_nodes_report_only_missing_node_names(monkeypatch):
    graph = {"1": {"class_type": "VAEDecode"}, "2": {"class_type": "ReferenceLatent"}}
    monkeypatch.setitem(diagnostics.TOOL_WORKFLOWS, IEDITOR, lambda: graph)
    monkeypatch.setattr(diagnostics, "ComfyAPIClient", lambda *_args, **_kwargs: SimpleNamespace(
        get_object_info=lambda: {"VAEDecode": {"unexpected": "private string"}},
    ))
    check = next(probe for probe in diagnostics.build_diagnostic_probes({}, IEDITOR) if probe.key == "nodes")
    assert check.run().details == ("ReferenceLatent",)


def test_diagnostics_in_settings_tree_in_both_languages_and_all_appearances(qtbot, monkeypatch):
    check = diagnostics.DiagnosticProbe("models", "Модели рабочего процесса", lambda: diagnostics.DiagnosticResult(
        "Требует внимания", "Отсутствуют модели: {}.", ("VAE",), "models",
    ))
    monkeypatch.setattr(diagnostics_page, "build_diagnostic_probes", lambda *_args: [check])
    localization = LocalizationManager()
    localization.apply_language("ru")
    store = ConfigStore(initial=deepcopy(DEFAULT_CONFIG), save=lambda _cfg: None)
    dialog = AppSettingsDialog(store, ThemeManager(), loc=localization)
    dialog.diagnostics_page._spawn = lambda work: work()
    qtbot.addWidget(dialog)
    dialog.show()
    index = next(i for i, (_title, page) in enumerate(dialog._sections) if page is dialog.diagnostics_page)
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(index))

    for mode in (LEGACY, GLASS_CITY, BLACK_TERMINAL):
        store.update({"studio_interface": mode})
        for language, title, detail in (("ru", "Диагностика", "Отсутствуют модели: VAE."),
                                         ("en", "Diagnostics", "Missing models: VAE.")):
            localization.apply_language(language)
            dialog.retranslate_ui()
            assert dialog.tree.currentItem().text(0) == title
            assert dialog.diagnostics_page.isVisible()
            assert detail in dialog.diagnostics_page.report()
