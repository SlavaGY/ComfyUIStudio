import asyncio
import os
from pathlib import Path

import httpx
import pytest

from comfyui_studio.ieditor.backend import config_store as editor
from comfyui_studio.ieditor.backend import main as editor_api
from comfyui_studio.ieditor.backend import storage_routes
from comfyui_studio.launcher.core import storage

FIRST = "00000000-0000-4000-8000-000000000001"
SECOND = "00000000-0000-4000-8000-000000000002"
THIRD = "00000000-0000-4000-8000-000000000003"
REF = "ieditor/ieditor_" + "a" * 64 + ".png"
ACTIVE_REF = "ieditor/ieditor_" + "b" * 64 + ".png"


@pytest.fixture
def roots(tmp_path, monkeypatch):
    base = tmp_path / "IEditor"
    values = storage.StorageRoots(base, tmp_path / "custom-sources", tmp_path / "out", tmp_path / "cache")
    for path in (values.history, values.sources, values.outputs / "IEditor", values.cache):
        path.mkdir(parents=True)
    monkeypatch.setattr(editor, "DATA_DIR", base)
    monkeypatch.setattr(storage, "active_port", lambda _mode: None)
    return values


def _file(path, data=b"image"):
    path.write_bytes(data)
    return path


def _items(data):
    return {entry.path: entry for entry in data.files}


def test_shared_source_survives_removing_one_record_and_active_assets_are_protected(roots):
    source = _file(roots.sources / Path(REF).name)
    active = _file(roots.sources / Path(ACTIVE_REF).name)
    editor.atomic_write_json(roots.history / "sources.json", {REF: str(source), ACTIVE_REF: str(active)})
    for prompt_id in (FIRST, SECOND):
        editor.remember_job({"prompt_id": prompt_id, "input_images": [REF], "result": {"state": "done"}})
    editor.remember_job({"prompt_id": THIRD, "input_images": [ACTIVE_REF]})
    checked = _items(storage.scan_storage(roots))
    assert checked[source].blocker == "shared"
    assert checked[active].blocker == "active"
    assert storage.update_metadata(FIRST, False) == "ok"
    assert storage.update_metadata(THIRD, False) == "active"
    assert editor.get_job(FIRST) is None
    assert editor.get_job(SECOND)["input_images"] == [REF]
    assert source.read_bytes() == b"image"
    checked = _items(storage.scan_storage(roots))
    assert checked[source].blocker == "shared"
    assert storage.update_metadata(FIRST, True) == "ok"
    assert editor.get_job(FIRST)["input_images"] == [REF]


def test_repeated_trash_operation_skips_successes_and_reports_locked_files(roots):
    cache_first = _file(roots.cache / ("1" * 32 + ".webp"))
    cache_second = _file(roots.cache / ("2" * 32 + ".webp"))
    unmanaged = _file(roots.cache / "unmanaged.webp")
    checked = _items(storage.scan_storage(roots))
    assert checked[unmanaged].blocker == "unmanaged"
    attempts = []

    def recycle(path):
        attempts.append(path)
        if path == cache_second:
            raise PermissionError("locked by another process")
        path.unlink()

    failed = storage.move_files_to_trash(roots, [checked[cache_first], checked[cache_second]], recycle)
    assert attempts == [cache_first, cache_second]
    assert len(failed) == 1 and failed[0].reason == "locked by another process"
    assert failed[0].item.path == cache_second
    retries = []

    def recycle_after_unlock(path):
        retries.append(path)
        path.unlink()

    assert storage.move_files_to_trash(roots, [entry.item for entry in failed], recycle_after_unlock) == []
    assert retries == [cache_second]
    assert unmanaged.exists()


def test_scan_and_delete_reject_junctions_symlinks_and_changed_files(roots, tmp_path):
    outside = tmp_path / "private"
    outside.mkdir()
    private = _file(outside / "external.png")
    link = roots.outputs / "IEditor" / "link"
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside), str(link))
        else:
            link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("This Windows account cannot create a test symlink")
    tracked = _file(roots.outputs / "IEditor" / "result.png")
    editor.remember_job({
        "prompt_id": FIRST,
        "result": {"state": "done", "images": [
            {"filename": "result.png", "subfolder": "IEditor", "type": "output"},
            {"filename": "external.png", "subfolder": "IEditor/link", "type": "output"},
            {"filename": "private.png", "subfolder": "IEditor/../..", "type": "output"},
        ]},
    })
    checked = _items(storage.scan_storage(roots))
    assert checked[tracked].blocker == ""
    assert link / private.name not in checked
    tracked.write_bytes(b"edited")
    moved = []
    failed = storage.move_files_to_trash(roots, [checked[tracked]], moved.append)
    assert failed[0].reason == "changed" and moved == []
    assert private.read_bytes() == b"image"


def test_user_roots_and_hard_link_deduplication(roots, tmp_path):
    original = _file(roots.sources / Path(REF).name)
    alias = roots.sources / ("ieditor_" + "c" * 64 + ".png")
    try:
        os.link(original, alias)
    except OSError:
        pytest.skip("This filesystem cannot create a test hard link")
    data = storage.scan_storage(roots)
    assert {original, alias} <= set(_items(data))
    assert data.size("sources") == original.stat().st_size
    options = storage.storage_roots({
        "root_path": str(tmp_path / "portable"),
        "ieditor": {"sources_dir": str(roots.sources), "storage_output_dir": str(roots.outputs)},
    })
    assert options.sources == roots.sources and options.outputs == roots.outputs


def test_storage_mutations_are_direct_loopback_only(roots, monkeypatch):
    source = _file(roots.sources / Path(REF).name)
    editor.remember_job({"prompt_id": FIRST, "input_images": [REF], "result": {"state": "done"}})
    config = roots.history / "launcher.json"
    editor.atomic_write_json(config, {
        "ieditor": {"sources_dir": str(roots.sources), "storage_output_dir": str(roots.outputs)},
    })
    monkeypatch.setattr(storage_routes, "CONFIG_PATH", config)
    monkeypatch.setattr(storage, "recycle_file", lambda path: path.unlink())
    item = _items(storage.scan_storage(roots))[source]
    request = {
        "files": [{"category": item.category, "root": str(roots.sources),
                   "relative": source.name, "fingerprint": list(item.fingerprint)}],
    }

    async def exercise():
        transport = httpx.ASGITransport(app=editor_api.app, client=("127.0.0.1", 49000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            tombstone = f"/api/local-storage/tombstone/{FIRST}"
            trash = "/api/local-storage/files"
            for headers in ({"x-studio-remote-proxy": "1"}, {"origin": "http://third-party.test"}):
                assert (await client.post(tombstone, json={"restore": False}, headers=headers)).status_code == 403
                assert (await client.post(trash, json=request, headers=headers)).status_code == 403
            assert source.exists()
            assert (await client.post(tombstone, json={"restore": False})).json() == {"outcome": "ok"}
            assert (await client.post(tombstone, json={"restore": True})).json() == {"outcome": "ok"}
            forged = {"files": [{**request["files"][0], "relative": "../outside.png"}]}
            assert (await client.post(trash, json=forged)).status_code == 422
            assert (await client.post(trash, json=request)).json() == {"failures": {}}
            assert not source.exists()

    asyncio.run(exercise())


@pytest.mark.parametrize("theme", ["legacy", "glass-city", "black-terminal"])
def test_storage_page_can_be_opened_in_each_appearance(qtbot, roots, monkeypatch, theme):
    from comfyui_studio.i18n import TRANSLATIONS
    from comfyui_studio.launcher.core.config_store import ConfigStore
    from comfyui_studio.launcher.ui.settings.storage_page import StorageSettingsPage
    from comfyui_studio.themes.studio_style import studio_stylesheet

    class English:
        @staticmethod
        def tr(text):
            return TRANSLATIONS["en"].get(text, text)

    monkeypatch.setattr(storage, "storage_roots", lambda _config: roots)
    editor.remember_job({"prompt_id": FIRST, "prompt": "Landscape", "result": {"state": "done"}})
    page = StorageSettingsPage(ConfigStore(initial={}), English())
    page.setStyleSheet(studio_stylesheet(theme, settings=True))
    qtbot.addWidget(page)
    page.show()
    qtbot.waitUntil(lambda: page.table.rowCount() == 1, timeout=5000)
    assert "IEditor history" in page.summary.text()
    assert page.table.item(0, 0).text() == "Landscape"
    page.search.setText("unrelated")
    assert page.table.rowCount() == 0
    page.search.setText("landscape")
    page.table.selectRow(0)
    assert page.remove_btn.isEnabled()
    assert page.remove_btn.text() == "Remove record"
