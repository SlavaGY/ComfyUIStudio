"""GET /api/v1/remote/status (§1.2 дорожной карты). Требует Bearer-
токен -- это первый эндпоинт, который реально дёргает уже сопряжённый
телефон (см. §1.5, критерий готовности), а не сам Studio UI."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response

from ...launcher.core.comfy_api import ComfyAPIClient
from ...launcher.core.imagine_process import is_imagine_available
from ...shared_theme import read_appearance
from .. import app_launcher, comfy_launcher, ieditor_launcher, lm_studio_launcher, pony_launcher
from ..auth import require_device, require_monitoring_device
from ..gpu_stats import get_gpu_stats
from ..models import RemoteStatus
from ..pc_status import PcStatus, current_pc_status
from ..state import runtime

router = APIRouter()

# ComfyAPIClient -- чистый HTTP-клиент без Qt-зависимостей (см. его
# докстринг в launcher/core/comfy_api.py), поэтому свободно
# переиспользуется здесь напрямую, без дублирования логики опроса --
# ровно то, что требует принцип "не дублировать существующую логику"
# (§0 дорожной карты).
_comfy_client = ComfyAPIClient()


@router.get("/pc-status", response_model=PcStatus | None)
async def get_pc_status(
    response: Response, _device_id: str = Depends(require_monitoring_device)
) -> PcStatus | None:
    response.headers["Cache-Control"] = "no-store"
    return current_pc_status()


@router.get("/appearance")
async def get_appearance(response: Response, _device_id: str = Depends(require_monitoring_device)):
    response.headers["Cache-Control"] = "no-store"
    return read_appearance()


def _studio_version() -> str:
    from comfyui_studio import __version__
    return __version__


@router.get("/status", response_model=RemoteStatus)
def get_status(_device_id: str = Depends(require_device)) -> RemoteStatus:
    comfy_running = (
        _comfy_client.is_available(port=runtime.comfy_port)
        if runtime.comfy_port
        else False
    )
    imagine_running = (
        is_imagine_available(runtime.imagine_port) if runtime.imagine_port else False
    )
    gpu_name, vram_used_mb, vram_total_mb = get_gpu_stats()
    return RemoteStatus(
        studio_version=_studio_version(),
        comfyui_running=comfy_running,
        comfyui_port=runtime.comfy_port,
        imagine_running=imagine_running,
        gpu_name=gpu_name,
        vram_used_mb=vram_used_mb,
        vram_total_mb=vram_total_mb,
    )


@router.post("/system/stop-server", status_code=200)
def stop_server(_device_id: str = Depends(require_device)) -> dict:
    """НОВОЕ (живая просьба: "запустить с телефона можем, а выключить
    нет" + "чтобы на ПК не появлялись фантомные процессы от предыдущих
    сессий") -- кнопка "Выключить сервер" на домашней странице терминала
    (routes/home.py). Порядок важен: сначала Imagine, ПОТОМ ComfyUI --
    остановка в обратном порядке (сперва ComfyUI) оставила бы Imagine
    жить дальше без своего backend'а (не крашится сам по себе, просто
    начинает отдавать ошибки на каждый запрос генерации) -- лишний
    ничего не решающий процесс до следующего ручного вмешательства,
    тот же класс "фантомного процесса", которого просит избежать отчёт,
    только на уровне Imagine, а не ComfyUI.

    Всегда 200, даже если что-то из двух уже было остановлено --
    stop_imagine()/stop_comfyui() оба тихо не делают ничего, если
    соответствующий `_process` уже None (см. их докстринги), это не
    ошибка с точки зрения телефона: "выключить" уже гарантированно
    выполнено, независимо от того, что конкретно пришлось останавливать
    по факту.

    НОВОЕ (живой отчёт: "кнопка выключает только то, что запущено с
    телефона, а то что запущено с ПК -- нет") -- stop_imagine()/
    stop_comfyui() теперь умеют находить и останавливать процесс и в
    этом случае тоже, через поиск PID по порту (см. process_by_port.py
    про то, почему это вообще было нужно -- Remote физически не имеет
    доступа к объекту процесса, запущенного другим ОС-процессом,
    Studio)."""
    lm_error = None
    try:
        lm_studio_launcher.stop()
    except RuntimeError as error:
        lm_error = str(error)
    ieditor_launcher.stop()
    pony_launcher.stop_pony()
    app_launcher.stop_imagine()
    comfy_launcher.stop_comfyui()
    if lm_error:
        raise HTTPException(500, lm_error)
    return {"status": "stopped"}
