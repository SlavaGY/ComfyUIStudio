"""One durable original per SHA-256, with paths independent of ComfyUI input."""

import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import BinaryIO

from comfyui_studio.jsonfile import atomic_write_json, load_json

from . import config_store, workflow

_lock = threading.Lock()


def _index() -> dict[str, str]:
    data = load_json(config_store.DATA_DIR / "sources.json", expected_type=dict).data
    return {key: value for key, value in data.items() if isinstance(key, str) and isinstance(value, str)} if isinstance(data, dict) else {}


def find(ref: str) -> Path | None:
    if not workflow.UPLOAD_REF.fullmatch(ref):
        return None
    with _lock:
        saved = _index().get(ref)
        if isinstance(saved, str):
            path = Path(saved)
            if path.is_file():
                return path
    return None


def link(ref: str, canonical_ref: str) -> None:
    """Keep an older UUID-based history reference pointing to the same file."""
    if not workflow.UPLOAD_REF.fullmatch(ref) or not workflow.UPLOAD_REF.fullmatch(canonical_ref):
        raise ValueError("Invalid IEditor source reference")
    with _lock:
        index = _index()
        index[ref] = index[canonical_ref]
        atomic_write_json(config_store.DATA_DIR / "sources.json", index)


def remember(ref: str, source: BinaryIO) -> Path:
    if not workflow.UPLOAD_REF.fullmatch(ref):
        raise ValueError("Invalid IEditor source reference")
    with _lock:
        index = _index()
        saved = index.get(ref)
        if isinstance(saved, str) and Path(saved).is_file():
            return Path(saved)
        directory = config_store.sources_dir()
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / ref.rsplit("/", 1)[1]
        if not target.is_file():
            # Publish only complete files; interrupted writes cannot leave a
            # truncated image that a later upload mistakes for a duplicate.
            descriptor, temporary = tempfile.mkstemp(prefix=".ieditor-", suffix=".tmp", dir=directory)
            try:
                with os.fdopen(descriptor, "wb") as output:
                    source.seek(0)
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                os.replace(temporary, target)
            finally:
                source.seek(0)
                if os.path.exists(temporary):
                    os.unlink(temporary)
        index[ref] = str(target)
        atomic_write_json(config_store.DATA_DIR / "sources.json", index)
        return target
