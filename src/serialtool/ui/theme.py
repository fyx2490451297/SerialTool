from pathlib import Path

from PyQt6.QtCore import QDir

LOG_LEVEL_COLORS = {
    "TRACE": "#718199",
    "DEBUG": "#91a0b8",
    "INFO": "#ffffff",
    "WARNING": "#f6cf65",
    "ERROR": "#ff7373",
    "CRITICAL": "#ff7373",
}

STYLESHEET = """
QWidget {
    background: #10151f; color: #dbe4f3;
    font-family: "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 13px;
}
QMainWindow { background: #10151f; }
QFrame#card { background: #18202e; border: 1px solid #293448; border-radius: 12px; }
QFrame#card QLabel, QFrame#card QCheckBox { background: transparent; }
QLabel#title { font-size: 25px; font-weight: 700; color: #f5f8ff; }
QLabel#subtitle, QLabel#muted { color: #91a0b8; }
QLabel#section { font-size: 14px; font-weight: 600; color: #f0f5ff; }
QLabel#badge {
    background: #232f43; border: 1px solid #34445c;
    border-radius: 12px; padding: 6px 14px; color: #b3c2d9;
}
QLabel#metric { color: #64d8c5; font-size: 16px; font-weight: 600; }
QLineEdit, QComboBox, QPlainTextEdit {
    background: #101824; border: 1px solid #35445c;
    border-radius: 7px; padding: 7px 9px; selection-background-color: #345c92;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border: 1px solid #64a7ff; }
QComboBox { min-height: 22px; padding-right: 22px; }
QComboBox::drop-down { border: none; width: 23px; }
QComboBox QAbstractItemView {
    background: #18202e; color: #dbe4f3; selection-background-color: #345c92;
    border: 1px solid #35445c; padding: 4px;
}
QPushButton {
    background: #243247; border: 1px solid #35465f;
    border-radius: 7px; padding: 8px 14px; font-weight: 600;
}
QPushButton:hover { background: #304360; border-color: #5680b3; }
QPushButton:pressed { background: #1e2b40; }
QPushButton#primary { background: #468cec; border-color: #468cec; color: #ffffff; }
QPushButton#primary:hover { background: #62a0f3; }
QPushButton#danger { background: #703841; border-color: #a65562; color: #ffe2e6; }
QPushButton:disabled { background: #202a39; color: #64738a; border-color: #2a3547; }
QWidget:disabled { color: #64738a; }
QCheckBox { spacing: 7px; }
QCheckBox::indicator {
    width: 15px; height: 15px; border-radius: 4px;
    border: 1px solid #536580; background: #101824;
}
QCheckBox::indicator:checked { background: #468cec; border-color: #8abcff; }
QPlainTextEdit#terminal {
    background: #0c111a; border: 1px solid #28374c; border-radius: 8px;
    padding: 12px; font-family: "Cascadia Mono", "Consolas", monospace; font-size: 13px;
}
QScrollBar:vertical { background: #111824; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: #374960; border-radius: 4px; min-height: 26px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollArea { border: none; background: transparent; }
QStatusBar { background: #151d2b; color: #91a0b8; border-top: 1px solid #293448; }
QToolTip { background: #243247; color: #eef5ff; border: 1px solid #456083; padding: 6px; }
QSplitter::handle { background: #10151f; width: 12px; }
"""

_assets = Path(__file__).parent / "assets"
_chevron = QDir.fromNativeSeparators(str(_assets / "chevron-down.svg"))
_check = QDir.fromNativeSeparators(str(_assets / "check.svg"))
STYLESHEET += f"""
QComboBox::down-arrow {{ image: url("{_chevron}"); width: 12px; height: 8px; }}
QCheckBox::indicator:checked {{ image: url("{_check}"); }}
"""
