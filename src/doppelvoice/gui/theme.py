"""Qt color tokens and styles. Keep speech-panel styles scoped to the main window."""
from __future__ import annotations

from typing import Literal

ThemeName = Literal["dark", "light"]

# 设计 token
TOKENS_DARK = {
    "bg":            "#1a1a2e",
    "bg_alt":        "#16162a",
    "surface":       "#2a2a3e",
    "surface_hover": "#3a3a4e",
    "border":        "#3a3a4e",
    "text":          "#e0e0e0",
    "text_muted":    "#888888",
    "text_dim":      "#666666",
    "primary":       "#82aeff",
    "primary_hover": "#4280f8",
    "meter":         "#43526d",
    "tint":          "#263756",
    "success_bg":    "#18483f",
    "error_bg":      "#442430",
    "danger":        "#ff6b6b",
    "warn":          "#ffd93d",
    "ok":            "#00d4aa",
}

TOKENS_LIGHT = {
    "bg":            "#ffffff",
    "bg_alt":        "#ffffff",
    "surface":       "#f8fafd",
    "surface_hover": "#e9eff8",
    "border":        "#e4e9f1",
    "text":          "#17243a",
    "text_muted":    "#64738a",
    "text_dim":      "#999999",
    "primary":       "#2765e7",
    "primary_hover": "#2059d0",
    "danger":        "#ba3945",
    "warn":          "#a36512",
    "ok":            "#008667",
    "meter":         "#cfdbed",
    "tint":          "#e8f1ff",
    "success_bg":    "#e6f8f1",
    "error_bg":      "#ffedea",
}


def _qss(t: dict[str, str]) -> str:
    return f"""
* {{
    font-family: "Microsoft YaHei UI", "Segoe UI", "Helvetica Neue", sans-serif;
}}

QMainWindow, QDialog, QWidget#central {{
    background-color: {t['bg']};
    color: {t['text']};
}}

QMenuBar {{
    background-color: {t['bg']};
    color: {t['text']};
    border: none;
    padding: 2px 4px;
}}
QMenuBar::item {{
    padding: 6px 12px;
    background-color: transparent;
}}
QMenuBar::item:selected {{
    background-color: {t['surface']};
    border-radius: 4px;
}}
QMenu {{
    background-color: {t['surface']};
    color: {t['text']};
    border: 1px solid {t['border']};
    padding: 4px;
}}
QMenu::item {{
    padding: 6px 24px;
    border-radius: 4px;
}}
QMenu::item:selected {{
    background-color: {t['primary']};
    color: {t['bg']};
}}
QMenu::separator {{
    height: 1px;
    background-color: {t['border']};
    margin: 4px 8px;
}}

QPushButton {{
    background-color: {t['surface']};
    color: {t['text']};
    border: 1px solid {t['border']};
    border-radius: 6px;
    padding: 8px 18px;
    font-weight: 500;
    min-height: 22px;
}}
QPushButton:hover:enabled {{
    background-color: {t['surface_hover']};
    border-color: {t['primary']};
}}
QPushButton:pressed:enabled {{
    background-color: {t['border']};
}}
QPushButton:disabled {{
    color: {t['text_dim']};
    background-color: {t['bg_alt']};
    border-color: {t['bg_alt']};
}}
QPushButton#primary {{
    background-color: {t['primary']};
    color: {t['bg']};
    border: none;
    font-weight: bold;
}}
QPushButton#primary:hover:enabled {{
    background-color: {t['primary_hover']};
}}
QPushButton#danger {{
    background-color: {t['danger']};
    color: white;
    border: none;
    font-weight: bold;
}}

QComboBox {{
    background-color: {t['surface']};
    color: {t['text']};
    border: 1px solid {t['border']};
    border-radius: 6px;
    padding: 6px 12px;
    min-height: 22px;
    min-width: 180px;
}}
QComboBox::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox QAbstractItemView {{
    background-color: {t['surface']};
    color: {t['text']};
    border: 1px solid {t['border']};
    selection-background-color: {t['primary']};
    selection-color: {t['bg']};
    padding: 4px;
}}

QLineEdit {{
    background-color: {t['surface']};
    color: {t['text']};
    border: 1px solid {t['border']};
    border-radius: 6px;
    padding: 8px 12px;
    selection-background-color: {t['primary']};
    selection-color: {t['bg']};
}}
QLineEdit:focus {{
    border-color: {t['primary']};
}}

QSpinBox, QDoubleSpinBox {{
    background-color: {t['surface']};
    color: {t['text']};
    border: 1px solid {t['border']};
    border-radius: 4px;
    padding: 4px 8px;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    width: 14px;
}}

QLabel {{
    color: {t['text']};
}}
QLabel#muted {{
    color: {t['text_muted']};
    font-size: 12px;
}}
QLabel#title {{
    font-size: 18px;
    font-weight: bold;
    color: {t['text']};
}}
QLabel#h2 {{
    font-size: 14px;
    font-weight: 600;
    color: {t['text']};
}}

QLabel#brand {{ font-size: 20px; font-weight: bold; }}
QLabel#logo {{ background: #2f70f6; border-radius: 10px; }}
QLabel#badge {{ font-size: 12px; font-weight: 600; border-radius: 12px; padding: 4px 10px; }}
QLabel#badge[state="ready"], QLabel#badge[state="raw"] {{ color: {t['ok']}; background: {t['success_bg']}; }}
QLabel#badge[state="busy"], QLabel#targetTag, QLabel#noteIcon {{ color: {t['primary']}; background: {t['tint']}; }}
QLabel#badge[state="error"] {{ color: {t['danger']}; background: {t['error_bg']}; }}
QLabel#badge[state="off"], QLabel#sourceTag {{ color: {t['text_muted']}; background: {t['surface']}; }}
QLabel#noteIcon {{ border-radius: 10px; }}
QLabel#sourceTag, QLabel#targetTag {{ font-size: 11px; border-radius: 5px; padding: 3px 6px; font-weight: 600; }}
QFrame#shortcutCard, QFrame#devices {{ border: 1px solid {t['border']}; border-radius: 12px; }}
QFrame#shortcutCard {{ background: {t['surface']}; }}
QLabel#keycap {{ background: {t['bg']}; border: 1px solid {t['border']}; border-radius: 5px; padding: 3px 8px; font-size: 12px; }}
QLabel#shortTranslate, QLabel#shortRaw {{ font-size: 14px; font-weight: 600; color: {t['primary']}; }}
QLabel#shortRaw {{ color: {t['ok']}; }}
QLabel#noteTitle {{ font-size: 16px; font-weight: 600; }}
QLabel#noteTip, QLabel#deviceTitle, QLabel#deviceArrow {{ color: {t['text_muted']}; font-size: 13px; }}
QLabel#deviceArrow {{ font-size: 21px; }}
QLabel#deviceValue {{ font-size: 13px; font-weight: 600; }}
QFrame#deviceLine {{ background-color: {t['border']}; margin: 0 14px; }}
QPushButton#quietButton, QPushButton#deviceRow {{
    background: transparent; color: {t['text_muted']}; font-size: 13px; padding: 4px 6px;
    border: none; min-width: 0; min-height: 0; border-radius: 8px;
}}
QPushButton#deviceRow {{ padding: 0; }}
QPushButton#quietButton:hover:enabled, QPushButton#deviceRow:hover:enabled {{ background: {t['surface_hover']}; }}
QPushButton#primaryAction, QPushButton#stopAction, QPushButton#secondaryAction {{
    border-radius: 9px; font-size: 14px; font-weight: 600; padding: 6px 10px; min-height: 0;
}}
QPushButton#primaryAction {{ color: white; border: 1px solid #2766de;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #3c7bff, stop:1 #2363ea); }}
QPushButton#primaryAction:hover {{ background: #2765e7; }}
QPushButton#stopAction {{ color: white; border: 1px solid #d64752; background: #df505c; }}
QPushButton#stopAction:hover {{ background: #cd4451; }}
QPushButton#stopAction:disabled {{ background: #b47980; border: none; }}
QPushButton#secondaryAction {{ background: {t['bg']}; border: 1px solid {t['border']}; }}
QPushButton#secondaryAction:hover:enabled {{ background: {t['surface']}; }}
QFrame#speechFooter {{ background: {t['surface']}; border-top: 1px solid {t['border']}; }}
QLabel#speechCost {{ font-size: 13px; font-weight: 600; }}
QLabel#feedback {{ font-size: 12px; padding: 4px; border-radius: 6px; color: {t['text_muted']}; }}
QLabel#feedback[error="true"] {{ color: {t['danger']}; background: {t['error_bg']}; }}

QGroupBox {{
    border: 1px solid {t['border']};
    border-radius: 10px;
    margin-top: 16px;
    padding-top: 12px;
    color: {t['text_muted']};
    font-weight: 500;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 8px;
    color: {t['text_muted']};
    font-size: 12px;
    text-transform: uppercase;
    letter-spacing: 1px;
}}

QTextEdit {{
    background-color: {t['bg_alt']};
    color: {t['text']};
    border: 1px solid {t['border']};
    border-radius: 8px;
    padding: 12px;
    font-size: 14px;
    selection-background-color: {t['primary']};
    selection-color: {t['bg']};
}}

QStatusBar {{
    background-color: {t['bg_alt']};
    color: {t['text_muted']};
    border-top: 1px solid {t['border']};
    padding: 4px 12px;
}}

QTabWidget::pane {{
    border: 1px solid {t['border']};
    border-radius: 8px;
    background-color: {t['bg_alt']};
    top: -1px;
}}
QTabBar::tab {{
    background-color: {t['surface']};
    color: {t['text']};
    padding: 8px 22px;
    border: 1px solid {t['border']};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    margin-right: 2px;
}}
QTabBar::tab:selected {{
    background-color: {t['bg_alt']};
    border-color: {t['primary']};
    color: {t['primary']};
    font-weight: bold;
}}

QSplitter::handle {{
    background-color: {t['border']};
}}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}

QCheckBox {{
    color: {t['text']};
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {t['border']};
    border-radius: 3px;
    background-color: {t['surface']};
}}
QCheckBox::indicator:checked {{
    background-color: {t['primary']};
    border-color: {t['primary']};
    image: none;
}}

QScrollBar:vertical {{
    background-color: {t['bg_alt']};
    width: 10px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background-color: {t['border']};
    border-radius: 5px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{
    background-color: {t['surface_hover']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
"""


def stylesheet(theme: ThemeName) -> str:
    tokens = TOKENS_DARK if theme == "dark" else TOKENS_LIGHT
    return _qss(tokens)


def tokens(theme: ThemeName) -> dict[str, str]:
    return TOKENS_DARK if theme == "dark" else TOKENS_LIGHT
