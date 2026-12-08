"""ComfyUI queue actions exposed by Studio's image tools."""

from typing import TYPE_CHECKING

from fastapi import HTTPException

from comfyui_studio.errors import ComfyUIError
from comfyui_studio.job_index import JobIndex, server_id

if TYPE_CHECKING:
    from comfyui_studio.imagine.backend.comfy_client import ComfyClient


def cancel_pending_job(client: "ComfyClient", prompt_id: str, source: str) -> dict[str, str]:
    if JobIndex().source(server_id(client.host, client.port), prompt_id) != source:
        raise HTTPException(404, "Job does not belong to this tool")
    try:
        cancelled = client.delete_pending(prompt_id)
    except ComfyUIError as exc:
        raise HTTPException(502, "Could not check the ComfyUI queue") from exc
    if not cancelled:
        raise HTTPException(409, "Job is no longer waiting in the queue")
    return {"state": "cancelled"}
