"""ComfyUI queue actions exposed by Studio's image tools."""

from collections import OrderedDict
from threading import Lock
from typing import TYPE_CHECKING

from fastapi import HTTPException

from comfyui_studio.errors import ComfyUIError
from comfyui_studio.job_index import JobIndex, server_id

if TYPE_CHECKING:
    from comfyui_studio.imagine.backend.comfy_client import ComfyClient

_cancelled: OrderedDict[tuple[str, str, str], None] = OrderedDict()
_cancelled_lock = Lock()


def interrupted(status: object) -> bool:
    messages = status.get("messages") if isinstance(status, dict) else None
    return isinstance(messages, list) and any(
        isinstance(entry, (tuple, list)) and entry and entry[0] == "execution_interrupted"
        for entry in messages
    )


def was_cancelled(client: "ComfyClient", prompt_id: str, source: str) -> bool:
    key = (server_id(client.host, client.port), prompt_id, source)
    with _cancelled_lock:
        return key in _cancelled


def cancel_pending_job(client: "ComfyClient", prompt_id: str, source: str) -> dict[str, str]:
    server = server_id(client.host, client.port)
    if JobIndex().source(server, prompt_id) != source:
        raise HTTPException(404, "Job does not belong to this tool")
    try:
        cancelled = client.delete_pending(prompt_id)
    except ComfyUIError as exc:
        raise HTTPException(502, "Could not check the ComfyUI queue") from exc
    if not cancelled:
        raise HTTPException(409, "Job is no longer waiting in the queue")
    key = (server, prompt_id, source)
    with _cancelled_lock:
        _cancelled[key] = None
        _cancelled.move_to_end(key)
        if len(_cancelled) > 1024:
            _cancelled.popitem(last=False)
    return {"state": "cancelled"}


def cancel_running_job(client: "ComfyClient", prompt_id: str, source: str) -> dict[str, str]:
    if JobIndex().source(server_id(client.host, client.port), prompt_id) != source:
        raise HTTPException(404, "Job does not belong to this tool")
    try:
        cancelled = client.cancel_running(prompt_id)
    except ComfyUIError as exc:
        raise HTTPException(502, "ComfyUI could not cancel this job by ID") from exc
    if not cancelled:
        raise HTTPException(409, "Job is no longer running")
    return {"state": "interrupting"}
