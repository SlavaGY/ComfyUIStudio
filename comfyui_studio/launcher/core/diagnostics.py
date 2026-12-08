"""Read-only Studio diagnostics with report fields chosen by each check."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ...errors import ComfyUIError
from ...ieditor.backend import workflow as editor_workflow
from ...imagine.backend import workflow as imagine_workflow
from ...imagine.backend.comfy_client import ComfyClient
from ...imagine_pony.backend import workflow as pony_workflow
from .comfy_api import ComfyAPIClient
from .config import validate_portable_root
from .constants import DEFAULT_CONFIG
from .imagine_process import is_imagine_available
from .launch_mode import COMFYUI, IEDITOR, IMAGINE, IMAGINE_PONY, LM_STUDIO_APP, RVC, mode_label
from .lm_studio_app_process import is_app_ready
from .remote_net import is_remote_available
from .rvc_process import is_port_in_use, is_rvc_available
from .workloads import active_ports

State = Literal["Доступно", "Требует внимания", "Не запущено", "Таймаут"]
Action = Literal["settings", "models"]
TOOL_WORKFLOWS = {
    IMAGINE: imagine_workflow.load_template,
    IMAGINE_PONY: pony_workflow.load_template,
    IEDITOR: editor_workflow.load_template,
}
MODEL_FIELDS = {
    "unet_name": "модель диффузии",
    "clip_name": "кодировщик текста",
    "clip_name1": "кодировщик текста",
    "clip_name2": "кодировщик текста",
    "vae_name": "VAE",
    "ckpt_name": "чекпойнт",
}
@dataclass(frozen=True)
class DiagnosticResult:
    state: State
    reason: str
    details: tuple[str | int, ...] = ()
    action: Action | None = None


@dataclass(frozen=True)
class DiagnosticProbe:
    key: str
    component: str
    run: Callable[[], DiagnosticResult]
    timeout_ms: int = 2500


def _section(cfg: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = cfg.get(key)
    return value if isinstance(value, dict) else {}


def _port(raw: Any) -> int | None:
    try:
        value = int(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if 1 <= value <= 65535 else None


def _portable(root: str) -> DiagnosticResult:
    ok, reason = validate_portable_root(root)
    if ok:
        return DiagnosticResult("Доступно", "Установка ComfyUI Portable найдена.")
    return DiagnosticResult("Требует внимания", reason, action="settings")


def _script(root: str, script: str) -> DiagnosticResult:
    if not root or not script:
        return DiagnosticResult("Требует внимания", "Выберите скрипт запуска ComfyUI.", action="settings")
    try:
        with (Path(root) / script).open("rb") as file:
            file.read(1)
    except OSError:
        return DiagnosticResult("Требует внимания", "Скрипт запуска отсутствует или недоступен.", action="settings")
    return DiagnosticResult("Доступно", "Выбранный скрипт запуска доступен для чтения.")


def _registry(ports: Mapping[str, int | None]) -> DiagnosticResult:
    active = active_ports()
    configured = Counter(port for port in ports.values() if port is not None)
    conflicts = sorted(port for port, count in configured.items() if count > 1)
    if conflicts:
        return DiagnosticResult("Требует внимания", "Несколько служб настроены на один порт: {}.", (", ".join(map(str, conflicts)),), "settings")
    if any(port is None for port in ports.values()):
        return DiagnosticResult("Требует внимания", "В настройках указан некорректный порт.", action="settings")
    return DiagnosticResult("Доступно", "Зарегистрировано работающих служб: {}.", (len(active),))


def _service(port: int | None, ready: Callable[[int], bool], *, expected: bool = True) -> DiagnosticResult:
    if port is None:
        return DiagnosticResult("Требует внимания", "В настройках указан некорректный порт.")
    if ready(port):
        return DiagnosticResult("Доступно", "Служба отвечает на порту {}.", (port,))
    if is_port_in_use(port, timeout=0.4):
        return DiagnosticResult("Требует внимания", "Порт {} занят, ожидаемая служба не отвечает.", (port,))
    if expected:
        return DiagnosticResult("Требует внимания", "Служба недоступна на порту {}.", (port,))
    return DiagnosticResult("Не запущено", "Порт {} свободен.", (port,))


def _comfy_ready(port: int) -> bool:
    stats = ComfyAPIClient(port, timeout=1.2).get_system_stats()
    return stats is not None and isinstance(stats.raw.get("system"), dict) and isinstance(stats.raw.get("devices"), list)


def _tool_nodes(mode: str, port: int | None) -> DiagnosticResult:
    graph = TOOL_WORKFLOWS[mode]()
    available = ComfyAPIClient(port, timeout=2).get_object_info()
    if not isinstance(available, dict):
        return DiagnosticResult("Требует внимания", "ComfyUI не вернул список узлов.")
    missing = sorted({node["class_type"] for node in graph.values()} - available.keys())
    if missing:
        return DiagnosticResult("Требует внимания", "Отсутствуют узлы: {}.", (", ".join(missing),))
    return DiagnosticResult("Доступно", "Все узлы рабочего процесса доступны.")


def _tool_models(mode: str, port: int | None) -> DiagnosticResult:
    if port is None:
        return DiagnosticResult("Требует внимания", "Не удалось получить список моделей ComfyUI.")
    client = ComfyClient("127.0.0.1", port, timeout=1.2)
    missing = []
    try:
        for node in TOOL_WORKFLOWS[mode]().values():
            for field, model in node["inputs"].items():
                if field in MODEL_FIELDS and isinstance(model, str) and model not in client.get_combo_options(node["class_type"], field):
                    missing.append(MODEL_FIELDS[field])
    except ComfyUIError:
        return DiagnosticResult("Требует внимания", "Не удалось получить список моделей ComfyUI.")
    if missing:
        return DiagnosticResult("Требует внимания", "Отсутствуют модели: {}.", tuple(dict.fromkeys(missing)), "models")
    return DiagnosticResult("Доступно", "Все модели рабочего процесса доступны.")


def build_diagnostic_probes(
    cfg: Mapping[str, Any], mode: str, running_port: int | None = None,
) -> list[DiagnosticProbe]:
    root = str(cfg.get("root_path") or "")
    script = str(cfg.get("script") or "")
    ports = {COMFYUI: _port(cfg.get("port", 8188))}
    for service in (IMAGINE, IMAGINE_PONY, IEDITOR, RVC, "remote"):
        ports[service] = _port(_section(cfg, service).get("port", _section(DEFAULT_CONFIG, service).get("port")))
    ports[LM_STUDIO_APP] = _port(_section(cfg, "lm_studio").get("ui_port", 7864))
    comfy = running_port or ports[COMFYUI]
    tool = mode_label(mode)
    return [
        DiagnosticProbe("portable", "ComfyUI Portable", lambda: _portable(root)),
        DiagnosticProbe("script", "Скрипт запуска", lambda: _script(root, script)),
        DiagnosticProbe("registry", "Реестр портов", lambda: _registry(ports)),
        DiagnosticProbe("comfy", "ComfyUI", lambda: _service(comfy, _comfy_ready)),
        DiagnosticProbe("tool", tool, lambda: _service(ports.get(mode), is_imagine_available, expected=False)),
        DiagnosticProbe("remote", "Remote", lambda: _service(ports["remote"], is_remote_available, expected=bool(_section(cfg, "remote").get("enabled")))),
        DiagnosticProbe("rvc", "Ultimate RVC", lambda: _service(ports[RVC], is_rvc_available, expected=False)),
        DiagnosticProbe("lm", "LM Studio", lambda: _service(ports[LM_STUDIO_APP], is_app_ready, expected=False)),
        DiagnosticProbe("nodes", "Узлы рабочего процесса", lambda: _tool_nodes(mode, comfy)),
        DiagnosticProbe("models", "Модели рабочего процесса", lambda: _tool_models(mode, comfy), timeout_ms=4500),
    ]
