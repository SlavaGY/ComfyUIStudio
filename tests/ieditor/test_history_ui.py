"""Regression checks for calendar boundaries and thumbnail DOM identity."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_history_ui():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required")
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(
        [node, str(Path(__file__).with_name("history_ui.cjs")),
         str(root / "comfyui_studio/ieditor/static/js/history.js")],
        capture_output=True, text=True, encoding="utf-8", timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr
