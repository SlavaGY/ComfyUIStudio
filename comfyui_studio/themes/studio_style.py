"""Shared Windows styling for the modern Studio interfaces."""

from dataclasses import dataclass

from ..studio_appearance import BLACK_TERMINAL, GLASS_CITY, INTERFACE_THEMES


@dataclass(frozen=True)
class StudioPalette:
    background: str
    panel: str
    border: str
    text: str
    muted: str
    accent: str
    selected: str
    font: str
    radius: int
    backdrop: str


_PALETTES = {
    GLASS_CITY: StudioPalette(
        background="#101f30",
        panel="rgba(29, 52, 73, 225)",
        border="#486783",
        text="#eef7ff",
        muted="#b3c9da",
        accent="#82f4f1",
        selected="#26485e",
        font='"Segoe UI"',
        radius=8,
        backdrop="qlineargradient(x1:0,y1:1,x2:1,y2:0,stop:0 #111f2e,stop:.58 #13283b,stop:1 #1c364b)",
    ),
    BLACK_TERMINAL: StudioPalette(
        background="#090d0d",
        panel="#111818",
        border="#334742",
        text="#e5eeeb",
        muted="#a6b7b2",
        accent="#a5e3cc",
        selected="#203632",
        font='"Consolas"',
        radius=2,
        backdrop="#090d0d",
    ),
}


def palette_for_theme(theme: str) -> StudioPalette | None:
    return next(
        (palette for mode, palette in _PALETTES.items() if INTERFACE_THEMES[mode] == theme),
        None,
    )


def studio_stylesheet(mode: str, *, settings: bool = False, global_style: bool = False) -> str:
    palette = _PALETTES.get(mode)
    if palette is None:
        return ""
    root = "" if global_style else "#studioSettings" if settings else "#studioDashboard"
    bg, panel, border = palette.background, palette.panel, palette.border
    text, muted, accent = palette.text, palette.muted, palette.accent
    font, radius = palette.font, palette.radius
    typography = (
        f"{root} QWidget"
        if settings
        else f"{root} QLabel, {root} QGroupBox, {root} QPushButton, {root} QComboBox"
    )
    background = (
        f"QWidget {{ background: {bg}; color: {text}; }}"
        if global_style
        else f"{root} {{ background: {palette.backdrop}; }}"
        f"{root} QWidget {{ background-color: transparent; color: {text}; }}"
    )
    shared = f"""
    {background}
    {typography} {{ font-family: {font}; }}
    {root} QLabel#mutedLabel, {root} QLabel#metricName {{ color: {muted}; }}
    {root} QGroupBox {{
        background: {panel}; border: 1px solid {border}; border-radius: {radius}px;
        margin-top: 10px; padding: 12px 8px 5px; font-weight: 600;
    }}
    {root} QGroupBox::title {{
        subcontrol-origin: margin; left: 11px; padding: 0 4px; color: {text};
    }}
    {root} QPushButton, {root} QToolButton, {root} QComboBox, {root} QLineEdit,
    {root} QSpinBox, {root} QDoubleSpinBox, {root} QPlainTextEdit, {root} QTextEdit {{
        background: {bg}; color: {text}; border: 1px solid {border}; border-radius: {radius}px;
        padding: 6px 9px; selection-background-color: {palette.selected}; selection-color: {text};
    }}
    {root} QPushButton, {root} QToolButton {{ background: {panel}; }}
    {root} QPushButton:hover, {root} QComboBox:hover,
    {root} QPushButton:focus, {root} QComboBox:focus, {root} QLineEdit:focus,
    {root} QSpinBox:focus, {root} QPlainTextEdit:focus, {root} QTextEdit:focus {{
        border-color: {accent};
    }}
    {root} QPushButton:hover {{ color: {accent}; }}
    {root} QPushButton:pressed {{ background: {palette.selected}; }}
    {root} QPushButton:disabled, {root} QComboBox:disabled, {root} QLineEdit:disabled,
    {root} QSpinBox:disabled, {root} QCheckBox:disabled {{ color: {muted}; }}
    {root} QComboBox QAbstractItemView {{
        background: {bg}; color: {text}; border: 1px solid {border};
        selection-background-color: {palette.selected}; selection-color: {accent};
    }}
    {root} QProgressBar {{
        color: {text}; background: {bg}; border: 1px solid {border};
        text-align: center; min-height: 18px;
    }}
    {root} QProgressBar::chunk {{ background: {border}; }}
    """
    if not (settings or global_style):
        return (
            shared
            + f"""
        {root} QLabel#dashboardTitle {{ font-size: 25px; font-weight: 700; }}
        {root} QLabel#dashboardStatus {{ color: {accent}; font-size: 13px; }}
        {root} QComboBox {{ background: {panel}; }}
        {root} QPlainTextEdit {{ padding: 0; }}
        {root} QProgressBar#generationProgress {{ background: transparent; border: 0; min-height: 40px; }}
        {root} QWidget#toolCard {{
            background: {bg}; border: 1px solid {border}; border-radius: {radius}px;
        }}
        {root} QPushButton#studioLaunch:enabled {{
            background: {accent}; color: {bg}; font-weight: 700;
        }}
        """
        )

    return (
        shared
        + f"""
    {root} QGroupBox::title {{ color: {accent}; }}
    {root} QMenuBar, {root} QMenu, {root} QStatusBar {{
        background: {panel}; color: {text};
    }}
    {root} QMenu::item:selected, {root} QMenuBar::item:selected {{
        background: {palette.selected}; color: {accent};
    }}
    {root} QScrollArea, {root} QScrollArea > QWidget > QWidget, {root} QLabel {{
        background: transparent;
    }}
    {root} QTreeWidget, {root} QListWidget, {root} QTableView {{
        background: {bg}; alternate-background-color: {panel}; color: {text};
        border: 1px solid {border}; border-radius: {radius}px;
        gridline-color: {border}; selection-background-color: {palette.selected};
        selection-color: {accent};
    }}
    {root} QTreeWidget::item {{ padding: 4px 5px; color: {text}; }}
    {root} QTreeWidget::item:hover {{ background: {panel}; }}
    {root} QTreeWidget::item:selected {{
        background: {palette.selected}; color: {accent};
    }}
    {root} QCheckBox::indicator {{
        width: 15px; height: 15px; border-radius: {min(radius, 4)}px;
        background: {bg}; border: 1px solid {border};
    }}
    {root} QCheckBox::indicator:hover {{ border-color: {accent}; }}
    {root} QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
    {root} QCheckBox::indicator:checked:disabled {{ background: {muted}; border-color: {border}; }}
    {root} QHeaderView::section {{
        background: {panel}; color: {text}; padding: 5px;
        border: none; border-bottom: 1px solid {border};
    }}
    {root} QTabWidget::pane {{ border: 1px solid {border}; }}
    {root} QTabBar::tab {{
        background: {bg}; color: {muted}; padding: 6px 9px; border: 1px solid {border};
    }}
    {root} QTabBar::tab:selected {{ background: {palette.selected}; color: {accent}; }}
    {root} QScrollBar {{ background: {bg}; }}
    {root} QScrollBar::handle {{ background: {border}; }}
    {root} QScrollBar::handle:hover {{ background: {muted}; }}
    """
    )
