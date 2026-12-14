"""Project command library. Only the explicit Send action requests a write."""

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from serialtool.core.commands import MAX_LIBRARY_BYTES, Command, dump_commands, load_commands
from serialtool.core.models import SerialToolError
from serialtool.ui.command_dialog import CommandDialog
from serialtool.ui.widgets import ElidedLabel, make_label

EXAMPLES = [
    Command("Device version", "Examples", "GET VERSION", "text", "crlf", False),
    Command("Device status", "Examples", "GET STATUS", "text", "crlf", False),
    Command("Read parameter", "Examples", "GET ${key}", "text", "lf", False),
]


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


class CommandPanel(QFrame):
    WIDTH = 320
    send_requested = pyqtSignal(object)
    load_requested = pyqtSignal(object)
    save_requested = pyqtSignal()
    close_requested = pyqtSignal()

    def __init__(self, settings, parent):
        super().__init__(parent)
        self.settings = settings
        self.setObjectName("commandPanel")
        self.setMinimumWidth(self.WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 16, 14, 14)
        layout.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(make_label("Commands", "section"), 1)
        self.new = QPushButton("+ New")
        self.new.clicked.connect(lambda: self.edit(Command("", "", "", "text", "lf", False)))
        top.addWidget(self.new)
        close = QPushButton("×")
        close.setObjectName("ghost")
        close.setToolTip("Close commands")
        close.clicked.connect(self.close_requested)
        top.addWidget(close)
        layout.addLayout(top)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search commands or groups")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        layout.addWidget(self.scroll, 1)
        self.save_editor = QPushButton("Save editor as command…")
        self.save_editor.clicked.connect(self.save_requested)
        layout.addWidget(self.save_editor)
        files = QHBoxLayout()
        for label, slot in [("Import JSON", self._import), ("Export JSON", self._export)]:
            button = QPushButton(label)
            button.setObjectName("ghost")
            button.clicked.connect(slot)
            files.addWidget(button)
        layout.addLayout(files)
        self.ready = False
        self.reload()

    def reload(self):
        defaults = [] if self.settings.current else EXAMPLES
        try:
            raw = self.settings.value("commands", dump_commands(defaults), type=str)
            self.commands = load_commands(raw)
            self._refresh()
        except SerialToolError:
            self.commands = []
            self._refresh("Invalid library. Import a backup.")

    def _refresh(self, empty="No commands yet. Click + New."):
        self.search.clear()
        content = QWidget()
        content.setObjectName("commandList")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(8)
        self.cards = []
        self.groups = {}
        for cmd in sorted(self.commands, key=lambda c: c.key):
            if cmd.group not in self.groups:
                title = ElidedLabel(cmd.group)
                title.setObjectName("fieldLabel")
                self.groups[cmd.group] = title
                layout.addWidget(title)
            card = CommandCard(cmd, self)
            card.send.setEnabled(self.ready)
            layout.addWidget(card)
            self.cards.append(card)
        self.empty = make_label("No matches" if self.commands else empty, "muted")
        layout.addWidget(self.empty)
        layout.addStretch()
        previous = self.scroll.takeWidget()
        if previous is not None:
            previous.deleteLater()
        self.scroll.setWidget(content)
        self._filter()

    def _filter(self):
        query = self.search.text().strip().casefold()
        shown = set()
        for card in self.cards:
            cmd = card.command
            match = any(query in s.casefold() for s in (*cmd.key, cmd.body))
            card.setVisible(match)
            if match:
                shown.add(cmd.group)
        for group, title in self.groups.items():
            title.setVisible(group in shown)
        self.empty.setVisible(not shown)

    def set_ready(self, ready):
        if ready != self.ready:
            self.ready = ready
            for card in self.cards:
                card.send.setEnabled(ready)

    def edit(self, draft, original=None):
        def submit(cmd):
            others = [c for c in self.commands if c != original]
            if any(c.key == cmd.key for c in others) and not self._ask(
                "Replace the existing command?"
            ):
                return False
            return self._store([c for c in others if c.key != cmd.key] + [cmd])

        dialog = CommandDialog(self, draft, {c.group for c in self.commands}, submit)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()
        dialog.name.setFocus()

    def _delete(self, cmd):
        if self._ask(f"Delete {cmd.group} / {cmd.name}?"):
            self._store([item for item in self.commands if item != cmd])

    def _ask(self, prompt):
        buttons = QMessageBox.StandardButton
        return (
            QMessageBox.question(self, "Commands", prompt, buttons.Yes | buttons.No, buttons.No)
            == buttons.Yes
        )

    def _store(self, commands):
        try:
            raw = dump_commands(commands)
            checked = load_commands(raw)
            self.settings.setValue("commands", raw)
            self.settings.check_saved()
        except SerialToolError as exc:
            QMessageBox.warning(self, "Commands", str(exc))
            return False
        self.commands = checked
        self._refresh()
        return True

    def _import(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Import commands", "", "JSON (*.json)")
        if not filename:
            return
        try:
            with Path(filename).open("rb") as stream:
                raw = stream.read(MAX_LIBRARY_BYTES + 1)
            commands = load_commands(raw.decode("utf-8-sig"))
            if self._ask(f"Replace the current library with {len(commands)} commands?"):
                self._store(commands)
        except (OSError, UnicodeError, SerialToolError) as exc:
            QMessageBox.warning(self, "Import failed", str(exc))

    def _export(self):
        filename, _ = QFileDialog.getSaveFileName(
            self, "Export commands", "commands.json", "JSON (*.json)"
        )
        if filename:
            try:
                Path(filename).write_text(
                    dump_commands(self.commands), encoding="utf-8", newline="\n"
                )
            except OSError as exc:
                QMessageBox.warning(self, "Export failed", str(exc))
