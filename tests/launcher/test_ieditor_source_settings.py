"""Native source folder picker persists without dropping IEditor settings."""

from comfyui_studio.launcher.ui.settings import comfyui_page


def test_choose_source_folder_keeps_port_and_extra_settings(qtbot, tmp_path, monkeypatch):
    page = comfyui_page.ComfyUISettingsPage({"ieditor": {"port": 7895, "future_option": True}})
    qtbot.addWidget(page)
    chosen = str(tmp_path / "originals")
    monkeypatch.setattr(comfyui_page.QFileDialog, "getExistingDirectory", lambda *args: chosen)
    with qtbot.waitSignal(page.changed):
        page.ieditor_sources_browse.click()
    assert page.collect()["ieditor"] == {"port": 7895, "sources_dir": chosen, "future_option": True}
    # Changing the archive location remains available while ComfyUI is running.
    page.set_editable(False)
    assert page.ieditor_sources_browse.isEnabled()
    assert page.ieditor_sources_edit.isEnabled()
    page.retranslate_ui()
