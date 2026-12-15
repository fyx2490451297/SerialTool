import ctypes
import sys
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QDir, QRectF, Qt
from PyQt6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QWidget

ASSETS_DIR = Path(__file__).parents[1] / "assets"

_DWMWA_USE_IMMERSIVE_DARK_MODE = 20
_DWMWA_CAPTION_COLOR = 35
_DWMWA_TEXT_COLOR = 36


@dataclass(frozen=True, slots=True)
class Theme:
    name: str
    stylesheet: str
    log_level_colors: dict[str, str]
    rx_color: str
    tx_color: str
    sys_color: str
    err_color: str
    badge_connected: str
    badge_transition: str
    badge_disconnected: str
    icon_color: str
    muted_icon_color: str
    rec_on_bg: str
    rec_on_fg: str
    rec_ready_bg: str
    rec_ready_fg: str
    rec_off_bg: str
    rec_off_fg: str
    titlebar_bg: str
    titlebar_fg: str


def _hex_to_colorref(color: str) -> int:
    qcolor = QColor(color)
    return qcolor.red() | (qcolor.green() << 8) | (qcolor.blue() << 16)


def apply_window_titlebar_theme(widget: QWidget, theme: Theme) -> None:
    """Sync the native Windows 10/11 title bar appearance with the active UI theme."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return
    hwnd = int(widget.winId())
    if not hwnd:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        dark_mode = ctypes.c_int(1 if theme.name == "dark" else 0)
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            _DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(dark_mode),
            ctypes.sizeof(dark_mode),
        )
        caption = ctypes.c_uint32(_hex_to_colorref(theme.titlebar_bg))
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            _DWMWA_CAPTION_COLOR,
            ctypes.byref(caption),
            ctypes.sizeof(caption),
        )
        text = ctypes.c_uint32(_hex_to_colorref(theme.titlebar_fg))
        dwmapi.DwmSetWindowAttribute(
            hwnd,
            _DWMWA_TEXT_COLOR,
            ctypes.byref(text),
            ctypes.sizeof(text),
        )
    except (AttributeError, OSError):
        pass


def _asset_url(filename: str) -> str:
    return QDir.fromNativeSeparators(str(ASSETS_DIR / filename))


def load_tinted_icon(filename: str, color: str, size: int = 15) -> QIcon:
    renderer = QSvgRenderer(str(ASSETS_DIR / filename))
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2.0)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(color))
    painter.end()
    return QIcon(pixmap)


def _build_stylesheet(
    *,
    bg_monitor: str,
    bg_sidebar: str,
    bg_surface: str,
    bg_control: str,
    bg_control_hover: str,
    bg_control_pressed: str,
    bg_disabled: str,
    bg_status: str,
    bg_card: str,
    border: str,
    border_subtle: str,
    border_hover: str,
    border_focus: str,
    text_primary: str,
    text_secondary: str,
    text_muted: str,
    text_disabled: str,
    metric_color: str,
    primary_bg: str,
    primary_hover: str,
    primary_pressed: str,
    primary_disabled_bg: str,
    primary_disabled_border: str,
    primary_disabled_fg: str,
    danger_bg: str,
    danger_hover: str,
    danger_border: str,
    pill_bg: str,
    pill_border: str,
    pill_fg: str,
    pill_hover_bg: str,
    pill_checked_bg: str,
    pill_checked_border: str,
    pill_checked_fg: str,
    selection_bg: str,
    selection_fg: str,
    scrollbar_handle: str,
    scrollbar_hover: str,
    chevron_asset: str,
) -> str:
    chevron = _asset_url(chevron_asset)
    check = _asset_url("check.svg")
    return f"""
QWidget {{
    background: {bg_monitor}; color: {text_primary};
    font-family: "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 13px;
}}
QMainWindow {{ background: {bg_monitor}; }}
QFrame#sidebar {{
    background: {bg_sidebar}; border: none; border-right: 1px solid {border_subtle};
}}
QFrame#commandPanel {{
    background: {bg_sidebar}; border: none; border-left: 1px solid {border_subtle};
}}
QFrame#commandPanel QScrollArea, QWidget#commandList {{ background: {bg_sidebar}; border: none; }}
QFrame#monitor {{ background: {bg_monitor}; border: none; }}
QFrame#resizeGrip {{ background: {border_hover}; border-radius: 2px; }}
QSplitterHandle:hover QFrame#resizeGrip {{ background: {border_focus}; }}
QFrame#divider {{ background: {border_subtle}; border: none; max-height: 1px; min-height: 1px; }}
QFrame#vdivider {{ background: {border_subtle}; border: none; max-width: 1px; min-width: 1px; }}
QFrame#logCard {{
    background: {bg_card}; border: 1px solid {border_subtle}; border-radius: 8px;
}}
QFrame#logCard QLabel {{ background: transparent; }}
QLabel, QCheckBox {{ background: transparent; }}
QLabel#muted {{ color: {text_muted}; }}
QLabel#fieldLabel {{ color: {text_secondary}; font-size: 12px; font-weight: 500; }}
QLabel#section {{ font-size: 14px; font-weight: 600; color: {text_primary}; }}
QLabel#badge {{
    background: transparent; border: none; padding: 0 12px; color: {text_muted}; font-weight: 600;
}}
QLabel#statusPill {{
    border-radius: 10px; padding: 2px 9px; font-size: 11px; font-weight: 600;
}}
QLabel#metric {{ color: {metric_color}; font-size: 15px; font-weight: 600; }}
QMenu {{ background: {bg_surface}; border: 1px solid {border}; padding: 4px; }}
QMenu::item {{ padding: 6px 24px 6px 12px; }}
QMenu::item:selected {{ background: {selection_bg}; color: {selection_fg}; }}
QMenu::separator {{ height: 1px; background: {border_subtle}; margin: 4px; }}
QSpinBox, QLineEdit, QComboBox, QPlainTextEdit {{
    background: {bg_control}; border: 1px solid {border};
    border-radius: 7px; padding: 6px 9px;
    selection-background-color: {selection_bg}; selection-color: {selection_fg};
    placeholder-text-color: {text_muted};
}}
QSpinBox:focus, QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {border_focus};
}}
QComboBox {{ min-height: 20px; padding-right: 22px; }}
QComboBox QLineEdit {{ background: transparent; border: none; border-radius: 0; padding: 0; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 11px; height: 7px; }}
QComboBox QAbstractItemView {{
    background: {bg_surface}; color: {text_primary};
    selection-background-color: {selection_bg}; selection-color: {selection_fg};
    border: 1px solid {border}; padding: 4px; outline: none;
}}
QPushButton {{
    background: {bg_control}; border: 1px solid {border}; color: {text_primary};
    border-radius: 7px; padding: 6px 12px; font-weight: 500;
}}
QPushButton:hover {{ background: {bg_control_hover}; border-color: {border_hover}; }}
QPushButton:pressed {{ background: {bg_control_pressed}; }}
QPushButton#ghost {{
    background: transparent; border: 1px solid {border_subtle}; color: {text_secondary};
    border-radius: 7px; padding: 4px 10px; font-size: 12px; font-weight: 500;
}}
QPushButton#ghost:hover {{
    background: {bg_control_hover}; border-color: {border_hover}; color: {text_primary};
}}
QPushButton#pill {{
    background: {pill_bg}; border: 1px solid {pill_border}; color: {pill_fg};
    border-radius: 7px; padding: 5px 12px; font-size: 12px; font-weight: 500;
}}
QPushButton#pill:hover {{ background: {pill_hover_bg}; border-color: {border_hover}; }}
QPushButton#pill:checked {{
    background: {pill_checked_bg}; border: 1px solid {pill_checked_border};
    color: {pill_checked_fg};
}}
QPushButton#primary {{
    background: {primary_bg}; border: 1px solid {primary_bg}; color: #ffffff; font-weight: 600;
}}
QPushButton#primary:hover {{ background: {primary_hover}; border-color: {primary_hover}; }}
QPushButton#primary:pressed {{ background: {primary_pressed}; border-color: {primary_pressed}; }}
QPushButton#danger {{
    background: {danger_bg}; border: 1px solid {danger_border}; color: #ffffff; font-weight: 600;
}}
QPushButton#danger:hover {{ background: {danger_hover}; border-color: {danger_hover}; }}
QPushButton:disabled {{
    background: {bg_disabled}; color: {text_disabled}; border-color: {border_subtle};
}}
QPushButton#primary:disabled {{
    background: {primary_disabled_bg}; border-color: {primary_disabled_border};
    color: {primary_disabled_fg};
}}
QWidget:disabled {{ color: {text_disabled}; }}
QCheckBox {{ spacing: 7px; color: {text_primary}; }}
QCheckBox::indicator {{
    width: 15px; height: 15px; border-radius: 4px;
    border: 1px solid {border_hover}; background: {bg_control};
}}
QCheckBox::indicator:checked {{
    background: {primary_bg}; border-color: {primary_bg}; image: url("{check}");
}}
QPlainTextEdit#terminal {{
    background: {bg_surface}; border: 1px solid {border_subtle}; border-radius: 8px;
    padding: 12px; font-family: "Cascadia Mono", "Consolas", monospace; font-size: 13px;
}}
QPlainTextEdit#sendEditor {{
    background: {bg_surface}; border: 1px solid {border_subtle};
    padding: 10px 12px; border-radius: 8px;
}}
QPlainTextEdit#terminal:focus, QPlainTextEdit#sendEditor:focus {{
    border: 1px solid {border_focus};
}}
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 2px; }}
QScrollBar::handle:vertical {{
    background: {scrollbar_handle}; border-radius: 4px; min-height: 26px;
}}
QScrollBar::handle:vertical:hover {{ background: {scrollbar_hover}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QStatusBar {{
    background: {bg_status}; color: {text_muted}; border-top: 1px solid {border_subtle};
}}
QStatusBar::item {{ border: none; }}
QToolTip {{
    background: {bg_surface}; color: {text_primary};
    border: 1px solid {border}; padding: 6px;
}}
"""


LIGHT_THEME = Theme(
    name="light",
    stylesheet=_build_stylesheet(
        bg_monitor="#f1f5f9",
        bg_sidebar="#ffffff",
        bg_surface="#ffffff",
        bg_control="#ffffff",
        bg_control_hover="#f8fafc",
        bg_control_pressed="#e2e8f0",
        bg_disabled="#f1f5f9",
        bg_status="#ffffff",
        bg_card="#f8fafc",
        border="#cbd5e1",
        border_subtle="#e2e8f0",
        border_hover="#94a3b8",
        border_focus="#2563eb",
        text_primary="#0f172a",
        text_secondary="#475569",
        text_muted="#64748b",
        text_disabled="#94a3b8",
        metric_color="#0d9488",
        primary_bg="#2563eb",
        primary_hover="#1d4ed8",
        primary_pressed="#1e40af",
        primary_disabled_bg="#e2e8f0",
        primary_disabled_border="#cbd5e1",
        primary_disabled_fg="#94a3b8",
        danger_bg="#dc2626",
        danger_hover="#b91c1c",
        danger_border="#dc2626",
        pill_bg="#ffffff",
        pill_border="#cbd5e1",
        pill_fg="#475569",
        pill_hover_bg="#f8fafc",
        pill_checked_bg="#eff6ff",
        pill_checked_border="#93c5fd",
        pill_checked_fg="#1d4ed8",
        selection_bg="#bfdbfe",
        selection_fg="#0f172a",
        scrollbar_handle="#cbd5e1",
        scrollbar_hover="#94a3b8",
        chevron_asset="chevron-down-light.svg",
    ),
    log_level_colors={
        "TRACE": "#94a3b8",
        "DEBUG": "#64748b",
        "INFO": "#0f172a",
        "WARNING": "#b45309",
        "ERROR": "#dc2626",
        "CRITICAL": "#b91c1c",
    },
    rx_color="#1e293b",
    tx_color="#0f766e",
    sys_color="#64748b",
    err_color="#dc2626",
    badge_connected="#0d9488",
    badge_transition="#d97706",
    badge_disconnected="#64748b",
    icon_color="#475569",
    muted_icon_color="#64748b",
    rec_on_bg="#dcfce7",
    rec_on_fg="#15803d",
    rec_ready_bg="#fef3c7",
    rec_ready_fg="#b45309",
    rec_off_bg="#f1f5f9",
    rec_off_fg="#64748b",
    titlebar_bg="#ffffff",
    titlebar_fg="#0f172a",
)

DARK_THEME = Theme(
    name="dark",
    stylesheet=_build_stylesheet(
        bg_monitor="#131720",
        bg_sidebar="#1a1f2b",
        bg_surface="#0e1118",
        bg_control="#222836",
        bg_control_hover="#2b3345",
        bg_control_pressed="#1a202c",
        bg_disabled="#1b202c",
        bg_status="#10141c",
        bg_card="#141923",
        border="#2e3748",
        border_subtle="#242c3b",
        border_hover="#475569",
        border_focus="#3b82f6",
        text_primary="#e2e8f0",
        text_secondary="#cbd5e1",
        text_muted="#8b9bb4",
        text_disabled="#5b6b82",
        metric_color="#5eead4",
        primary_bg="#2563eb",
        primary_hover="#3b82f6",
        primary_pressed="#1d4ed8",
        primary_disabled_bg="#222836",
        primary_disabled_border="#2c3547",
        primary_disabled_fg="#5b6b82",
        danger_bg="#dc2626",
        danger_hover="#ef4444",
        danger_border="#dc2626",
        pill_bg="#1e2432",
        pill_border="#2d3648",
        pill_fg="#94a3b8",
        pill_hover_bg="#273042",
        pill_checked_bg="#1e3a5f",
        pill_checked_border="#3b82f6",
        pill_checked_fg="#93c5fd",
        selection_bg="#2563eb",
        selection_fg="#ffffff",
        scrollbar_handle="#334155",
        scrollbar_hover="#475569",
        chevron_asset="chevron-down.svg",
    ),
    log_level_colors={
        "TRACE": "#7c8ea8",
        "DEBUG": "#94a3b8",
        "INFO": "#f1f5f9",
        "WARNING": "#fbbf24",
        "ERROR": "#f87171",
        "CRITICAL": "#f87171",
    },
    rx_color="#cbd5e1",
    tx_color="#5eead4",
    sys_color="#94a3b8",
    err_color="#f87171",
    badge_connected="#5eead4",
    badge_transition="#fbbf24",
    badge_disconnected="#8b9bb4",
    icon_color="#cbd5e1",
    muted_icon_color="#8b9bb4",
    rec_on_bg="#143326",
    rec_on_fg="#4ade80",
    rec_ready_bg="#3b2f15",
    rec_ready_fg="#fbbf24",
    rec_off_bg="#222836",
    rec_off_fg="#8b9bb4",
    titlebar_bg="#10141c",
    titlebar_fg="#e2e8f0",
)

DEFAULT_THEME = "light"
THEMES: dict[str, Theme] = {"light": LIGHT_THEME, "dark": DARK_THEME}
LOG_LEVEL_COLORS = THEMES[DEFAULT_THEME].log_level_colors
STYLESHEET = THEMES[DEFAULT_THEME].stylesheet


def get_theme(name: str) -> Theme:
    return THEMES.get(name, THEMES[DEFAULT_THEME])
