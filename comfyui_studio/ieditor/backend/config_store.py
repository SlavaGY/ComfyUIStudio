"""Persistent form and job history, separate from the other Studio apps."""

import os
import threading
from pathlib import Path
from typing import Any

from comfyui_studio import app_paths
from comfyui_studio.jsonfile import atomic_write_json, load_json

DATA_DIR = Path(os.environ.get("IEDITOR_DATA_DIR") or Path(app_paths.studio_data_dir()) / "ieditor")
_lock = threading.Lock()
_jobs_cache: tuple[tuple, list, dict[str, dict[str, Any]]] | None = None


def connection():
    return {
        "host": os.environ.get("IEDITOR_COMFY_HOST", "127.0.0.1"),
        "port": int(os.environ.get("IEDITOR_COMFY_PORT", "8188")),
    }


def sources_dir():
    # Read on demand so a folder selected in Studio applies without restarting
    # IEditor, including an instance started by Remote.
    from comfyui_studio.launcher.core.constants import CONFIG_PATH

    data = load_json(CONFIG_PATH).data
    settings = data.get("ieditor", {}) if isinstance(data, dict) else {}
    chosen = settings.get("sources_dir", "") if isinstance(settings, dict) else ""
    return Path(chosen).expanduser().resolve() if chosen else (DATA_DIR / "sources").resolve()


def load_state():
    with _lock:
        data = load_json(DATA_DIR / "state.json").data
        return data if isinstance(data, dict) else {}


def save_state(state):
    with _lock:
        atomic_write_json(DATA_DIR / "state.json", state)


def _jobs_snapshot():
    """Return read-only history data and its index while the caller holds _lock."""
    global _jobs_cache
    path = DATA_DIR / "jobs.json"
    try:
        stat = path.stat()
        signature = (path, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    except OSError:
        signature = None
    if _jobs_cache is not None and _jobs_cache[0] == signature:
        return _jobs_cache[1], _jobs_cache[2]

    data = load_json(path, expected_type=list).data
    index: dict[str, dict[str, Any]] = {}
    if not isinstance(data, list):
        _jobs_cache = None
        return [], index
    for job in data:
        if isinstance(job, dict) and isinstance(prompt_id := job.get("prompt_id"), str):
            index.setdefault(prompt_id, job)
    _jobs_cache = (signature, data, index) if signature is not None else None
    return data, index


def load_jobs():
    with _lock:
        jobs, _index = _jobs_snapshot()
        return jobs


def get_job(prompt_id: str) -> dict[str, Any] | None:
    with _lock:
        _jobs, index = _jobs_snapshot()
        return index.get(prompt_id)


def remember_job(job):
    global _jobs_cache
    with _lock:
        path = DATA_DIR / "jobs.json"
        data = load_json(path, expected_type=list).data
        jobs = data if isinstance(data, list) else []
        atomic_write_json(path, [job, *jobs])
        _jobs_cache = None


def save_result(prompt_id, result):
    global _jobs_cache
    with _lock:
        path = DATA_DIR / "jobs.json"
        data = load_json(path, expected_type=list).data
        if not isinstance(data, list):
            return
        for job in data:
            if isinstance(job, dict) and job.get("prompt_id") == prompt_id:
                job["result"] = result
                atomic_write_json(path, data)
                _jobs_cache = None
                return
