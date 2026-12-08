"""Resolve a Studio job's selected output and preserve it for PromptVault."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, cast

from .app_paths import studio_data_dir
from .errors import ComfyUIError
from .imagine.backend import workflow as imagine
from .imagine.backend.comfy_client import ComfyClient
from .imagine_pony.backend import workflow as pony
from .job_index import JobIndex, server_id
from .jsonfile import atomic_write_json

SOURCES = {"imagine", "imagine_pony"}
MAX_RESULT_BYTES = 32 * 1024 * 1024


class ResultTransferError(ValueError):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


@dataclass(frozen=True)
class SelectedResult:
    server: str
    source: str
    prompt_id: str
    output_index: int
    view_url: str
    metadata: dict


def _safe_components(filename, subfolder):
    if not isinstance(filename, str) or not isinstance(subfolder, str):
        return False
    folder_parts = subfolder.replace("\\", "/").split("/") if subfolder else []
    return "/" not in filename and "\\" not in filename and all(
        name not in {"", ".", ".."} and not any(char in name for char in (":", "\x00"))
        for name in [filename, *folder_parts]
    )


def select_result(client: ComfyClient, source: str, prompt_id: str, output_index: int) -> SelectedResult:
    try:
        prompt_id = str(uuid.UUID(prompt_id))
    except ValueError as exc:
        raise ResultTransferError("invalid") from exc
    if source not in SOURCES or type(output_index) is not int or output_index < 0:
        raise ResultTransferError("invalid")
    server = server_id(client.host, client.port)
    if JobIndex().source(server, prompt_id) != source:
        raise ResultTransferError("unowned")
    try:
        entry = client.get_history(prompt_id)
        if not isinstance(entry, dict):
            raise ResultTransferError("missing")
        images = imagine.find_output_images(entry)
    except ComfyUIError as exc:
        raise ResultTransferError("unavailable") from exc
    except (AttributeError, TypeError) as exc:
        raise ResultTransferError("invalid") from exc
    if output_index >= len(images):
        raise ResultTransferError("missing")
    image = images[output_index]
    if image["type"] not in {"output", "temp"} or not _safe_components(image["filename"], image["subfolder"]):
        raise ResultTransferError("invalid")
    url = client.view_image_url(image["filename"], image["subfolder"], image["type"])
    return SelectedResult(server, source, prompt_id, output_index, url, _result_metadata(entry, source))


def _result_metadata(entry, source):
    submitted = entry.get("prompt")
    graph = submitted[2] if isinstance(submitted, list) and len(submitted) > 2 else {}
    if not isinstance(graph, dict):
        graph = {}
    workflow = imagine if source == "imagine" else pony

    def read(node_id, key, default=""):
        node = graph.get(node_id)
        inputs = node.get("inputs") if isinstance(node, dict) else None
        value = inputs.get(key) if isinstance(inputs, dict) else None
        return value if isinstance(value, type(default)) else default

    metadata = {
        "positive_text": read(getattr(workflow, "NODE_POSITIVE_TEXT", ""), "text"),
        "negative_text": read(workflow.NODE_NEGATIVE_TEXT, "text"),
        "steps": read(workflow.NODE_SCHEDULER, "steps", 0),
        "cfg": read(workflow.NODE_SAMPLER, "cfg", 0.0),
        "seed": read(workflow.NODE_SAMPLER, "noise_seed", 0),
        "sampler_name": read(workflow.NODE_SAMPLER_SELECT, "sampler_name"),
        "model_name": read(getattr(workflow, "NODE_CHECKPOINT", ""), "ckpt_name"),
    }
    if source == "imagine_pony":
        metadata["prompt_builder_state"] = read(pony.NODE_BUILDER, "state_json")
        metadata["selected_characters"] = read(pony.NODE_CHARACTERS, "selected_names")
        metadata["negative_text"] = metadata["negative_text"] or read(pony.NODE_BUILDER, "extra_negative")
    return metadata


@contextmanager
def fetch_result(result: SelectedResult) -> Iterator[BinaryIO]:
    import httpx

    with tempfile.SpooledTemporaryFile(max_size=1024 * 1024) as output:
        try:
            with httpx.stream("GET", result.view_url, timeout=30.0, trust_env=False) as response:
                if response.status_code == 404:
                    raise ResultTransferError("missing")
                response.raise_for_status()
                size = 0
                for chunk in response.iter_bytes(chunk_size=64 * 1024):
                    size += len(chunk)
                    if size > MAX_RESULT_BYTES:
                        raise ResultTransferError("too_large")
                    output.write(chunk)
        except httpx.HTTPError as exc:
            raise ResultTransferError("unavailable") from exc
        output.seek(0)
        yield cast(BinaryIO, output)


def image_extension(header: bytes) -> str:
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if header.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "webp"
    if header[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    raise ResultTransferError("invalid_image")


def save_to_promptvault(result: SelectedResult, root: Path | None = None) -> Path:
    directory = root if root is not None else Path(studio_data_dir()) / "promptvault_results"
    directory.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(f"{result.server}/{result.prompt_id}/{result.output_index}".encode()).hexdigest()
    record = directory / f"{key}.json"
    if record.is_file() and any((directory / f"{key}.{ext}").is_file() for ext in ("png", "jpg", "webp", "gif")):
        return record
    with fetch_result(result) as image:
        extension = image_extension(image.read(16))
        image.seek(0)
        target = directory / f"{key}.{extension}"
        fd, tmp_name = tempfile.mkstemp(dir=directory, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as spool:
                shutil.copyfileobj(image, spool)
                spool.flush()
                os.fsync(spool.fileno())
            os.replace(tmp_name, target)
        finally:
            Path(tmp_name).unlink(missing_ok=True)
    atomic_write_json(record, {
        **result.metadata,
        "timestamp": datetime.now().astimezone().isoformat(),
        "prompt_id": result.prompt_id,
        "source": result.source,
        "output_index": result.output_index,
        "images": [{"file": target.name, "seed": result.metadata.get("seed")}],
    })
    return record
