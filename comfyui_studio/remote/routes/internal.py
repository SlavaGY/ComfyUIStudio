"""POST /api/v1/remote/internal/generation-progress (этап 3 дорожной
карты, "Пошаговый прогресс").

Не часть публичного контракта Remote API для телефона -- это
внутренний канал приёма от ДРУГОГО Studio-процесса (Imagine, см.
comfyui_studio/imagine/backend/progress_forwarder.py), поэтому защищён
той же проверкой "только с 127.0.0.1", что и pairing/devices (см.
local_guard.py), а не Bearer-токеном устройства: вызывающая сторона —
не сопряжённый телефон, а сам Imagine на этом же ПК."""

from __future__ import annotations

import os
import secrets

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel

from ...studio_appearance import TELEMETRY_KEY_ENV
from ..local_guard import require_loopback
from ..models import SshConfigPush, SshConfigPushResult
from ..pc_status import PcStatus, publish_pc_status
from ..ssh_config_store import ssh_config_store
from ..ws_hub import hub

router = APIRouter(dependencies=[Depends(require_loopback)])


class GenerationProgressPayload(BaseModel):
    prompt_id: str
    value: int
    max: int


@router.post("/internal/pc-status", status_code=204, response_model=None, response_class=Response)
async def post_pc_status(payload: PcStatus, x_studio_telemetry: str = Header(default="")) -> None:
    key = os.environ.get(TELEMETRY_KEY_ENV)
    if not key or not secrets.compare_digest(key.encode(), x_studio_telemetry.encode()):
        raise HTTPException(403, "Требуется ключ мониторинга Studio.")
    publish_pc_status(payload)


@router.post("/internal/generation-progress", status_code=204, response_model=None, response_class=Response)
async def post_generation_progress(payload: GenerationProgressPayload) -> None:
    await hub.broadcast(
        {
            "type": "generation.progress",
            "prompt_id": payload.prompt_id,
            "value": payload.value,
            "max": payload.max,
        }
    )


@router.post("/internal/ssh-config", response_model=SshConfigPushResult)
def post_ssh_config(payload: SshConfigPush) -> SshConfigPushResult:
    """Studio присылает результат Setup-SshAccess.ps1 (этап 3 аудита).
    Только с loopback (зависимость роутера). Приватный ключ нигде не
    логируется и не попадает в тексты ошибок."""
    if "PRIVATE KEY" not in payload.private_key:
        # Живой тест 2026-09-27: однажды вместо ключа пришёл дамп
        # PowerShell-объекта. Отклоняем с понятным текстом, не повторяя
        # присланное значение в ответе.
        raise HTTPException(
            status_code=422,
            detail="private_key не похож на приватный ключ (нет строки PRIVATE KEY).",
        )
    version = ssh_config_store.push(
        username=payload.username.strip(),
        ssh_port=payload.ssh_port,
        host=payload.host.strip(),
        private_key=payload.private_key,
    )
    return SshConfigPushResult(key_version=version)
