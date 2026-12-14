"""Project command library. Only the explicit Send action requests a write."""

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from serialtool.core.commands import MAX_LIBRARY_BYTES, Command, dump_commands, load_commands
from serialtool.core.models import SerialToolError
from serialtool.ui.commands.card import CommandCard
from serialtool.ui.commands.editor import CommandDialog
from serialtool.ui.common.widgets import ElidedLabel, make_label

EXAMPLES = [
    Command("Device version", "Examples", "GET VERSION", "text", "crlf", False),
    Command("Device status", "Examples", "GET STATUS", "text", "crlf", False),
    Command("Read parameter", "Examples", "GET ${key}", "text", "lf", False),
]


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
