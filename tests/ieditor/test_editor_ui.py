"""Exercise IEditor UI behavior in a lightweight DOM harness."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(("harness", "script"), [
    ("history_ui.cjs", "history.js"),
    ("model_readiness_ui.cjs", "app.js"),
    ("transfer_ui.cjs", "transfer.js"),
])
def test_editor_ui(harness, script):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [node, str(Path(__file__).with_name(harness)),
         str(root / "comfyui_studio/ieditor/static/js" / script)],
        capture_output=True, text=True, encoding="utf-8", timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
