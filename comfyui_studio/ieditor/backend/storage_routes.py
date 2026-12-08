"""Loopback-only storage mutations shared with the desktop launcher."""

import ipaddress
import time
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from comfyui_studio.jsonfile import OK, load_json
from comfyui_studio.launcher.core import storage
from comfyui_studio.launcher.core.constants import CONFIG_PATH

from . import config_store

router = APIRouter(prefix="/api/local-storage")


def _require_desktop(request: Request) -> None:
    try:
        direct = request.client is not None and ipaddress.ip_address(request.client.host).is_loopback
    except ValueError:
        direct = False
    if not direct or any(header in request.headers for header in (
        "origin", "sec-fetch-site", "x-studio-remote-proxy",
    )):
        raise HTTPException(403, "Desktop storage action required")


class TombstoneRequest(BaseModel):
    restore: bool


@router.post("/tombstone/{prompt_id}")
def tombstone(request: Request, prompt_id: uuid.UUID, body: TombstoneRequest):
    _require_desktop(request)
    if not config_store.storage_use_lock.acquire(timeout=1):
        return {"outcome": "unavailable"}
    try:
        outcome = config_store.set_job_deleted(str(prompt_id), None if body.restore else time.time())
    finally:
        config_store.storage_use_lock.release()
    return {"outcome": outcome}


class TrashFile(BaseModel):
    category: Literal["sources", "outputs"]
    root: str = Field(max_length=2048)
    relative: str = Field(max_length=2048)
    fingerprint: tuple[int, int, int, int]


class TrashRequest(BaseModel):
    files: list[TrashFile] = Field(max_length=500)


@router.post("/files")
def trash_files(request: Request, body: TrashRequest):
    _require_desktop(request)
    config = load_json(CONFIG_PATH)
    if config.status != OK:
        raise HTTPException(503, "Storage configuration unavailable")
    roots = storage.storage_roots(config.data)
    items = []
    for spec in body.files:
        root = roots.path(spec.category)
        relative = Path(spec.relative)
        if (
            root is None or root != Path(spec.root) or not relative.parts or relative.anchor
            or ".." in relative.parts or ":" in spec.relative
        ):
            raise HTTPException(422, "Invalid managed storage path")
        items.append(storage.StorageFile(spec.category, root / relative, spec.fingerprint[3], spec.fingerprint))
    if not config_store.storage_use_lock.acquire(timeout=1):
        return {"failures": {str(item.path): "unavailable" for item in items}}
    try:
        failures = storage.move_files_to_trash(roots, items, storage.recycle_file)
    finally:
        config_store.storage_use_lock.release()
    return {"failures": {str(entry.item.path): entry.reason for entry in failures}}
