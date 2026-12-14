"""Project command library. Only the explicit Send action requests a write."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QVBoxLayout,
)

from serialtool.ui.common.widgets import ElidedLabel, make_label


class CommandCard(QFrame):
    def __init__(self, cmd, panel):
        super().__init__()
        self.setObjectName("logCard")
        self.command = cmd
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 10, 10)
        layout.setSpacing(6)
        row = QHBoxLayout()
        name = ElidedLabel(cmd.name)
        name.setObjectName("section")
        row.addWidget(name, 1)
        self.more = QPushButton("•••")
        self.more.setToolTip("Load, edit or delete")
        self.more.setObjectName("ghost")
        menu = QMenu(self.more)
        self.load = menu.addAction("Load into editor")
        self.load.triggered.connect(lambda: panel.load_requested.emit(cmd))
        self.edit_action = menu.addAction("Edit…")
        self.edit_action.triggered.connect(lambda: panel.edit(cmd, original=cmd))
        menu.addSeparator()
        menu.addAction("Delete…", lambda: panel._delete(cmd))
        self.more.setMenu(menu)
        row.addWidget(self.more)
        layout.addLayout(row)
        body = cmd.body if len(cmd.body) <= 256 else cmd.body[:255] + "…"
        preview = ElidedLabel(body.replace("\n", " ↵ "))
        layout.addWidget(preview)
        footer = QHBoxLayout()
        info = f"{cmd.mode.upper()}  ·  {cmd.ending.upper()}"
        if cmd.confirm:
            info += "  ·  Confirm"
        footer.addWidget(make_label(info, "fieldLabel"), 1)
        self.send = QPushButton("Send…" if cmd.parameters or cmd.confirm else "Send")
        self.send.setObjectName("primary")
        self.send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send.setAccessibleName("Send " + cmd.name)
        self.send.clicked.connect(lambda: panel.send_requested.emit(cmd))
        footer.addWidget(self.send)
        layout.addLayout(footer)
