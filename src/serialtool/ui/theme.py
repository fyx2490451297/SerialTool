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
    background: #11161b; color: #e2e5ef;
    font-family: "Segoe UI", "Microsoft YaHei", sans-serif; font-size: 13px;
}
QMainWindow { background: #11161b; }
QFrame#sidebar { background: transparent; border: none; border-right: 1px solid #2c3542; }
QFrame#monitor { background: transparent; border: none; }
QLabel, QCheckBox { background: transparent; }
QLabel#muted { color: #959daf; }
QLabel#section { font-size: 14px; font-weight: 600; color: #eef0f7; }
QLabel#badge { background: transparent; border: none; padding: 0 12px; color: #959daf; }
QLabel#metric { color: #70c4b8; font-size: 16px; font-weight: 600; }
QLineEdit, QComboBox, QPlainTextEdit {
    background: #10171e; border: 1px solid #303a49;
    border-radius: 7px; padding: 7px 9px; selection-background-color: #315d96;
}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus { border: 1px solid #64a7ff; }
QComboBox { min-height: 22px; padding-right: 22px; }
QComboBox QLineEdit { background: transparent; border: none; border-radius: 0; padding: 0; }
QComboBox::drop-down { border: none; width: 23px; }
QComboBox QAbstractItemView {
    background: #18212b; color: #e2e5ef; selection-background-color: #315d96;
    border: 1px solid #303a49; padding: 4px;
}
QPushButton {
    background: #1a2430; border: 1px solid #303a49;
    border-radius: 7px; padding: 8px 14px;
}
QPushButton:hover { background: #243242; border-color: #536b8a; }
QPushButton:pressed { background: #142030; }
QPushButton#primary { background: #307bea; border-color: #4789e8; color: #ffffff; }
QPushButton#primary:hover { background: #438cf5; }
QPushButton#secondary { background: #11171e; }
QPushButton#secondary:hover { background: #243242; }
QFrame#sidebar QPushButton#primary { font-weight: 600; }
QPushButton#danger { background: #703841; border-color: #a65562; color: #ffe2e6; }
QPushButton:disabled { background: #1a2430; color: #64738a; border-color: #2a3547; }
QPushButton#primary:disabled { background: #307bea; border-color: #4789e8; color: #bcd4f6; }
QWidget:disabled { color: #64738a; }
QCheckBox { spacing: 7px; }
QCheckBox::indicator {
    width: 15px; height: 15px; border-radius: 4px;
    border: 1px solid #485466; background: #10171e;
}
QCheckBox::indicator:checked { background: #448bdf; border-color: #77a6e2; }
QPlainTextEdit#terminal {
    background: #0b1118; border: 1px solid #303a49; border-radius: 8px;
    padding: 12px; font-family: "Cascadia Mono", "Consolas", monospace; font-size: 13px;
}
QPlainTextEdit#sendEditor { background: #0b1118; padding: 12px; border-radius: 8px; }
QScrollBar:vertical { background: #11161b; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: #354151; border-radius: 4px; min-height: 26px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QStatusBar { background: #0b1015; color: #959daf; border: none; }
QStatusBar::item { border: none; }
QToolTip { background: #243247; color: #eef5ff; border: 1px solid #456083; padding: 6px; }
"""

_assets = Path(__file__).parent / "assets"
_chevron = QDir.fromNativeSeparators(str(_assets / "chevron-down.svg"))
_check = QDir.fromNativeSeparators(str(_assets / "check.svg"))
STYLESHEET += f"""
QComboBox::down-arrow {{ image: url("{_chevron}"); width: 12px; height: 8px; }}
QCheckBox::indicator:checked {{ image: url("{_check}"); }}
"""
