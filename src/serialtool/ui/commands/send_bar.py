"""Session history and explicit repeat controls."""

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QSpinBox,
    QWidget,
)

from serialtool.core.commands import Command


class CommandBar(QWidget):
    selected = pyqtSignal(object)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.history: list[Command] = []
        self.library = QPushButton("Commands")
        self.library.setCheckable(True)
        self.library.setObjectName("pill")
        self.library.setToolTip("Show or hide saved commands")
        self.recent = QPushButton("History")
        self.history_menu = QMenu(self.recent)
        self.recent.setMenu(self.history_menu)
        self.history_menu.aboutToShow.connect(self._populate_history)
        self.recent.setEnabled(False)
        self.confirm = QCheckBox("Confirm")
        self.confirm.setToolTip("Require confirmation before sending or starting a repeat")
        self.interval = QSpinBox()
        self.interval.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.interval.setRange(50, 3600000)
        self.interval.setValue(1000)
        self.interval.setSuffix(" ms")
        self.interval.setToolTip("Delay after each successful write")
        self.repeat = QPushButton("Repeat")
        self.repeat.setCheckable(True)
        self.repeat.setObjectName("pill")
        self.repeat.setEnabled(False)
        self.library.setFixedHeight(34)
        self.recent.setFixedHeight(34)
        for control in (self.interval, self.repeat):
            control.setFixedSize(100, 34)
        layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.library)
        row.addWidget(self.recent)
        row.addWidget(self.confirm)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.setSpacing(8)
        row.addStretch()
        row.addWidget(self.interval)
        row.addWidget(self.repeat)
        self.reload()

    def reload(self):
        self.clear_history()
        self.confirm.setChecked(False)
        self.interval.setValue(1000)

    def _populate_history(self):
        menu = self.history_menu
        menu.clear()
        for cmd in self.history:
            preview = cmd.body[:60].replace("\n", " ↵ ").replace("&", "&&")
            label = f"{cmd.mode.upper()} · {cmd.ending.upper()}   {preview}"
            menu.addAction(label).triggered.connect(lambda checked, c=cmd: self.selected.emit(c))
        menu.addSeparator()
        menu.addAction("Clear history", self.clear_history)

    def clear_history(self):
        self.history.clear()
        self.recent.setEnabled(False)

    def remember(self, cmd: Command):
        if cmd in self.history:
            self.history.remove(cmd)
        self.history.insert(0, cmd)
        del self.history[50:]
        self.recent.setEnabled(not self.repeat.isChecked())
