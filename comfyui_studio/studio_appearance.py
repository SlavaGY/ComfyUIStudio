"""Shared appearance identifiers and home-screen assets for Studio."""

from pathlib import Path

LEGACY = "legacy"
GLASS_CITY = "glass-city"
BLACK_TERMINAL = "black-terminal"
INTERFACE_THEMES = {GLASS_CITY: "Glass City", BLACK_TERMINAL: "Black Terminal"}
INTERFACE_MODES = {
    LEGACY: "Классический (Legacy)",
    GLASS_CITY: "Город под стеклом",
    BLACK_TERMINAL: "Чёрный терминал",
}
TELEMETRY_KEY_ENV = "COMFYUI_STUDIO_TELEMETRY_KEY"
UI_ASSETS = Path(__file__).with_name("remote") / "static"


def interface_mode(value):
    return value if isinstance(value, str) and value in INTERFACE_MODES else LEGACY
