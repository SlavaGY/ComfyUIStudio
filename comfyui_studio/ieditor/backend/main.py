"""IEditor API: uploads, one/two-reference editing, and persistent results."""

import asyncio
import hashlib
import logging
import time
import uuid
from contextlib import asynccontextmanager, suppress
from io import BufferedIOBase
from pathlib import PurePosixPath
from tempfile import SpooledTemporaryFile
from typing import BinaryIO, Literal, cast
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from comfyui_studio.imagine.backend.comfy_client import ComfyClient, ComfyUIError
from comfyui_studio.imagine.backend.workflow import find_output_images
from comfyui_studio.job_index import JobIndex, server_id
from comfyui_studio.web_common import (
    CachedStaticFiles,
    CachePolicyMiddleware,
    mount_common_static,
    register_ui_prefs,
    static_dir,
)
from comfyui_studio.web_common.image_stream import stream_image
from comfyui_studio.web_common.queue_actions import cancel_pending_job

from . import config_store, source_store, workflow

log = logging.getLogger(__name__)
HISTORY_RETRY_SECONDS = 3


async def _retry_history_writes():
    while True:
        await asyncio.sleep(HISTORY_RETRY_SECONDS)
        await run_in_threadpool(config_store.retry_pending_jobs)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    task = asyncio.create_task(_retry_history_writes())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="IEditor — ComfyUI Studio", lifespan=_lifespan)
app.add_middleware(CachePolicyMiddleware)
register_ui_prefs(app)
MAX_UPLOAD_BYTES = 32 * 1024 * 1024


def get_client(timeout=10.0):
    return ComfyClient(**config_store.connection(), timeout=timeout)


class FormState(BaseModel):
    prompt: str = Field(default="", max_length=20000)
    images: list[str] = Field(default_factory=list, max_length=2)
    steps: int = Field(default=4, ge=1, le=150)
    cfg: float = Field(default=1.0, ge=0, le=30, allow_inf_nan=False)
    sampler_name: str = Field(default="euler_ancestral", max_length=100)
    megapixels: float = Field(default=1.0, ge=0.25, le=2.0, allow_inf_nan=False)
    seed: int = Field(default=0, ge=0, le=workflow.MAX_SEED)
    randomize_seed: bool = True

    @field_validator("images")
    @classmethod
    def valid_images(cls, images):
        if images:
            workflow.validate_images(images)
        return images


class DraftState(FormState):
    revision: int = Field(default=0, ge=0, le=2**53 - 1)


@app.get("/api/config")
def config():
    defaults = workflow.defaults()
    client = get_client()
    missing = []
    samplers = [defaults["sampler_name"], "euler", "heun"]
    try:
        for node, field, key in (
            ("UNETLoader", "unet_name", "model"),
            ("CLIPLoader", "clip_name", "text_encoder"),
            ("VAELoader", "vae_name", "vae"),
        ):
            if defaults[key] not in client.get_combo_options(node, field):
                missing.append(defaults[key])
        samplers = client.get_combo_options("KSamplerSelect", "sampler_name") or samplers
    except ComfyUIError:
        return {"defaults": defaults, "samplers": samplers, "alive": False, "missing": []}
    return {"defaults": defaults, "samplers": samplers, "alive": True, "missing": missing}


@app.get("/api/state")
def state():
    try:
        return config_store.load_state()
    except OSError as exc:
        raise HTTPException(503, "Draft is unavailable") from exc


@app.put("/api/state")
def save_state(body: DraftState):
    try:
        revision = config_store.save_state(body.model_dump(exclude={"revision"}), body.revision)
    except config_store.DraftConflict as exc:
        raise HTTPException(409, {"code": "draft_conflict", "draft": exc.draft}) from exc
    except OSError as exc:
        raise HTTPException(503, "Draft is unavailable") from exc
    return {"ok": True, "revision": revision}


@app.get("/api/comfyui/status")
def comfy_status():
    return {"alive": get_client().is_alive()}


@app.post("/api/comfyui/free-memory")
def free_memory():
    try:
        get_client().free_memory()
    except ComfyUIError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"ok": True}


def image_format(header):
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "webp", "image/webp"
    if header[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    raise HTTPException(400, "Поддерживаются изображения PNG, JPEG, WebP и GIF.")


@app.post("/api/upload-image")
def upload_image(file: UploadFile):
    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    if not 0 < size <= MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Размер изображения должен быть от 1 байта до 32 МБ.")
    extension, mime = image_format(file.file.read(16))
    file.file.seek(0)
    # Content-addressed inputs survive browser/Remote sessions and are shared by
    # all edits using the same bytes. ComfyUI already needs this one input copy.
    digest = hashlib.file_digest(cast(BufferedIOBase, file.file), "sha256").hexdigest()
    file.file.seek(0)
    name = f"ieditor_{digest}.{extension}"
    try:
        source_store.remember(f"ieditor/{name}", file.file)
    except OSError as exc:
        log.exception("Could not archive IEditor source")
        raise HTTPException(500, "Не удалось сохранить исходник. Проверьте папку исходников IEditor в настройках Studio.") from exc
    client = get_client(60.0)
    try:
        with httpx.Client(timeout=60.0, trust_env=False) as http:
            response = http.post(
                f"{client.base_url}/upload/image",
                files={"image": (name, file.file, mime)},
                data={"type": "input", "subfolder": "ieditor", "overwrite": "true"},
            )
            response.raise_for_status()
            uploaded = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, f"Не удалось загрузить изображение в ComfyUI: {exc}") from exc
    ref = f"{uploaded.get('subfolder', '')}/{uploaded.get('name', '')}"
    if ref != f"ieditor/{name}":
        raise HTTPException(502, "ComfyUI вернул неожиданный путь загруженного изображения.")
    return {"image": ref, "url": image_url(uploaded["name"], "ieditor", "input")}


def image_url(filename, subfolder="", image_type="output"):
    return "api/image?" + urlencode({"filename": filename, "subfolder": subfolder, "type": image_type})


@app.post("/api/generate")
def generate(body: FormState):
    try:
        graph, seed = workflow.build_graph(workflow.load_template(), body.model_dump())
    except workflow.WorkflowValidationError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        config_store.check_history_writable()
    except config_store.HistoryUnavailable as exc:
        raise HTTPException(503, history_error(exc)) from exc
    try:
        client = get_client(30.0)
        prompt_id = client.queue_prompt(graph)
    except ComfyUIError as exc:
        raise HTTPException(502, f"ComfyUI отклонил задание: {exc}") from exc
    defaults = workflow.defaults()
    job = {
        "prompt_id": prompt_id,
        "seed": seed,
        "created_at": time.time(),
        "image_count": len(body.images),
        "prompt": body.prompt.strip(),
        "input_images": list(body.images),
        "parameters": {
            **body.model_dump(exclude={"images", "prompt"}),
            "seed": seed,
            **{key: defaults[key] for key in ("model", "text_encoder", "vae")},
        },
    }
    saved = config_store.remember_job(job)
    JobIndex().register(server_id(client.host, client.port), prompt_id, "ieditor")
    return saved


def history_error(exc: config_store.HistoryUnavailable):
    return {"code": "history_unavailable", "history": exc.history}


@app.get("/api/jobs")
def jobs():
    return JSONResponse(config_store.job_history())


@app.get("/api/jobs/health")
def jobs_health():
    return config_store.job_history_health()


@app.post("/api/jobs/recover")
def recover_jobs():
    try:
        config_store.recover_history()
    except config_store.HistoryUnavailable as exc:
        raise HTTPException(409, history_error(exc)) from exc
    return JSONResponse(config_store.job_history())


@app.get("/api/jobs/{prompt_id}")
def job_detail(prompt_id: uuid.UUID):
    job = config_store.get_job(str(prompt_id))
    if job is None:
        raise HTTPException(404, {"code": "ieditor_job_not_found"})
    return job


@app.post("/api/jobs/{prompt_id}/restore")
def restore_job(prompt_id: uuid.UUID):
    job = config_store.get_job(str(prompt_id))
    if job is None:
        raise HTTPException(404, "Задание IEditor не найдено.")
    refs = job.get("input_images") or []
    if not refs:
        raise HTTPException(409, "В этой записи не сохранены исходные изображения.")
    try:
        workflow.validate_images(refs)
    except workflow.WorkflowValidationError as exc:
        raise HTTPException(409, "В записи сохранены некорректные ссылки на исходники.") from exc
    restored = []
    for ref in refs:
        path = source_store.find(ref)
        if path:
            with path.open("rb") as source:
                restored.append(upload_image(UploadFile(file=source)))
            continue
        # Older entries can be imported into the archive while ComfyUI still
        # has the input. Bound memory and size just as for a browser upload.
        filename = ref.rsplit("/", 1)[1]
        client = get_client(60.0)
        try:
            with SpooledTemporaryFile(max_size=1024 * 1024) as source:
                with httpx.Client(timeout=60.0, trust_env=False) as http:
                    with http.stream("GET", client.view_image_url(filename, "ieditor", "input")) as response:
                        response.raise_for_status()
                        size = 0
                        for chunk in response.iter_bytes():
                            size += len(chunk)
                            if size > MAX_UPLOAD_BYTES:
                                raise HTTPException(413, "Исходное изображение больше 32 МБ.")
                            source.write(chunk)
                source.seek(0)
                uploaded = upload_image(UploadFile(file=cast(BinaryIO, source)))
                source_store.link(ref, uploaded["image"])
                restored.append(uploaded)
        except httpx.HTTPError as exc:
            raise HTTPException(404, "Исходник не найден в архиве и недоступен в ComfyUI.") from exc
    return {"prompt": job.get("prompt", ""), "images": restored}


def execution_error(entry):
    for kind, detail in reversed(entry.get("status", {}).get("messages", [])):
        if kind == "execution_error":
            return str(detail.get("exception_message") or detail.get("exception_type") or kind).strip()
        if kind == "execution_interrupted":
            return "Генерация остановлена."
    return "ComfyUI сообщил об ошибке выполнения."


@app.get("/api/generate/{prompt_id}/status")
def generation_status(prompt_id: uuid.UUID):
    target = str(prompt_id)
    saved = config_store.get_job(target)
    if not saved:
        return {"state": "unknown"}
    persistence = {"persistence_pending": True} if saved.get("persistence_pending") else {}
    if saved.get("result"):
        return {**saved["result"], **persistence}
    client = get_client()
    try:
        entry = client.get_history(str(prompt_id))
        if entry is not None:
            status = entry.get("status", {})
            if status.get("status_str") == "error" or status.get("completed") is False:
                interrupted = any(kind == "execution_interrupted" for kind, _detail in status.get("messages", []))
                result = {"state": "cancelled" if interrupted else "error", "error": execution_error(entry), "images": []}
            else:
                images = find_output_images(entry)
                result = {
                    "state": "done" if images else "error",
                    "images": [{**img, "url": image_url(img["filename"], img["subfolder"], img["type"])} for img in images],
                }
                if not images:
                    result["error"] = "ComfyUI завершил задание без изображения."
            result["completed_at"] = time.time()
            return config_store.save_result(target, result)
        running, position = client.get_queue_position(str(prompt_id))
    except ComfyUIError as exc:
        raise HTTPException(502, str(exc)) from exc
    if running:
        return {"state": "running", **persistence}
    if position is not None:
        return {"state": "pending", "queue_position": position, **persistence}
    return {"state": "unknown", **persistence}


@app.post("/api/generate/{prompt_id}/interrupt")
def interrupt(prompt_id: uuid.UUID):
    # Do not stop a generation submitted by another Studio app or browser.
    target = str(prompt_id)
    job = config_store.get_job(target)
    if job is None:
        raise HTTPException(404, "Задание IEditor не найдено.")
    if job.get("result"):
        return {"ok": True, **generation_status(prompt_id)}
    client = get_client()
    try:
        running, position = client.get_queue_position(target)
        if running:
            client._post("/interrupt", {"prompt_id": target})
            return {"ok": True, "state": "interrupting"}
        elif position is not None:
            client._post("/queue", {"delete": [target]})
            result = {"state": "cancelled", "images": [], "completed_at": time.time()}
            return {"ok": True, **config_store.save_result(target, result)}
    except ComfyUIError as exc:
        raise HTTPException(502, str(exc)) from exc
    # It may have finished between the click and the queue check.
    return {"ok": True, **generation_status(prompt_id)}


@app.post("/api/generate/{prompt_id}/cancel-pending")
def cancel_pending(prompt_id: uuid.UUID):
    target = str(prompt_id)
    job = config_store.get_job(target)
    if job is None:
        raise HTTPException(404, "Задание IEditor не найдено.")
    if job.get("result"):
        raise HTTPException(409, "Задание уже завершено.")
    cancel_pending_job(get_client(), target, "ieditor")
    result = {"state": "cancelled", "images": [], "completed_at": time.time()}
    return config_store.save_result(target, result)


@app.get("/api/image")
async def image(filename: str, subfolder: str = "", type: Literal["input", "output", "temp"] = "output"):
    for part in (filename, subfolder):
        path = PurePosixPath(part.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts or ":" in part:
            raise HTTPException(400, "Недопустимый путь изображения.")
    if type == "input":
        archived = source_store.find(f"{subfolder}/{filename}")
        if archived:
            return FileResponse(archived)
    client = get_client(30.0)
    return await stream_image(client.view_image_url(filename, subfolder, type), client.timeout)


mount_common_static(app)
# Reuse Studio's existing components and six theme palettes verbatim.
app.mount("/studio-style", CachedStaticFiles(directory=static_dir("imagine_pony")), name="studio-style")
app.mount("/", CachedStaticFiles(directory=static_dir("ieditor"), html=True), name="static")
