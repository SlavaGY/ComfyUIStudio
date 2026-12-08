"""ComfyUI startup profiles and synchronized legacy launch fields."""

import math
from copy import deepcopy

from .config import LAUNCH_ARG_DEFS, find_run_scripts

PROFILES_KEY = "comfyui_launch_profiles"
DEFAULT_PROFILE_ID = "main"
DEFAULT_PROFILE_NAME = "Основной"
PROFILE_VERSION = 1


def launch_values(config):
    return {
        "script": config.get("script", ""),
        "launch_args": deepcopy(config.get("launch_args", {})),
    }


def read_profiles(config):
    raw = config.get(PROFILES_KEY)
    if isinstance(raw, dict) and raw.get("version") == PROFILE_VERSION:
        profiles = raw.get("profiles")
        active = raw.get("active_id")
        if isinstance(profiles, dict) and isinstance(active, str) and active in profiles and all(
            isinstance(key, str)
            and isinstance(value, dict)
            and isinstance(value.get("name"), str)
            and isinstance(value.get("script"), str)
            and isinstance(value.get("launch_args"), dict)
            for key, value in profiles.items()
        ):
            return deepcopy(raw)
    return {
        "version": PROFILE_VERSION,
        "active_id": DEFAULT_PROFILE_ID,
        "profiles": {DEFAULT_PROFILE_ID: {"name": DEFAULT_PROFILE_NAME, **launch_values(config)}},
    }


def synchronize_profiles(config):
    """Persist the schema and the launch fields older Studio consumers read."""
    if not any(key in config for key in ("script", "launch_args", PROFILES_KEY)):
        return config
    result = dict(config)
    profiles = read_profiles(result)
    active = profiles["profiles"][profiles["active_id"]]
    active.update(launch_values({**active, **result}))
    result[PROFILES_KEY] = profiles
    result.update(launch_values(active))
    return result


def profile_problem(profile, root):
    if profile["script"] not in find_run_scripts(root):
        return "Скрипт профиля отсутствует в папке ComfyUI."
    args = profile["launch_args"]
    enabled = {key for key, value in args.items() if isinstance(value, dict) and value.get("enabled")}
    if len(enabled & {"cpu", "lowvram", "novram", "highvram", "gpu_only"}) > 1:
        return "Выберите один режим использования памяти или CPU."
    for arg in LAUNCH_ARG_DEFS:
        if arg["id"] in enabled and arg.get("value_required") and not str(args[arg["id"]].get("value", "")).strip():
            return "Для выбранного аргумента требуется значение."
    if "reserve_vram" in enabled:
        try:
            reserve = float(args["reserve_vram"]["value"])
        except (ValueError, KeyError, TypeError):
            return "Укажите объём резерва VRAM в гигабайтах."
        if not math.isfinite(reserve) or reserve < 0:
            return "Укажите объём резерва VRAM в гигабайтах."
    return ""
