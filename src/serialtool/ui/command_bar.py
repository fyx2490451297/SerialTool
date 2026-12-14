"""Command library, session history and explicit repeat controls."""

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QWidget,
)

from serialtool.core.commands import (
    MAX_LIBRARY_BYTES,
    Command,
    dump_commands,
    load_commands,
    render,
)
from serialtool.core.models import SerialToolError
from serialtool.ui.profiles import Profiles


class CommandBar(QWidget):
    selected = pyqtSignal(object)
    save_requested = pyqtSignal()

    def __init__(self, settings: Profiles, parent: QWidget):
        super().__init__(parent)
        self.settings = settings
        self.history: list[Command] = []
        self.commands: list[Command] = []
        self.source: Command | None = None
        self.library = QPushButton("Commands")
        self.library.setToolTip("Select a template to fill the editor, or save with ${name}")
        self.library_menu = QMenu(self.library)
        self.library.setMenu(self.library_menu)
        self.library_menu.aboutToShow.connect(self._populate)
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
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.library)
        row.addWidget(self.recent)
        row.addWidget(self.confirm)
        row.addStretch()
        row.addWidget(self.interval)
        row.addWidget(self.repeat)
        self.reload()

    def reload(self):
        self.source = None
        self.clear_history()
        self.commands = []
        self.library.setText("Commands")
        self.confirm.setChecked(False)
        self.interval.setValue(1000)
        try:
            self.commands = load_commands(self.settings.value("commands", "[]", type=str))
        except SerialToolError:
            self.library.setText("Invalid library")
            self.library.setToolTip("Saved commands could not be loaded. Import a valid backup.")

    def _populate(self):
        menu = self.library_menu
        menu.clear()
        menu.addAction("Save editor as command…", lambda: self.save_requested.emit())
        menu.addSeparator()
        groups = {}
        for cmd in sorted(self.commands, key=lambda c: c.key):
            if cmd.group not in groups:
                groups[cmd.group] = menu.addMenu(cmd.group.replace("&", "&&"))
            action = groups[cmd.group].addAction(cmd.name.replace("&", "&&"))
            action.triggered.connect(lambda checked, c=cmd: self.choose(c))
        if self.commands:
            remove = menu.addMenu("Delete command")
            for cmd in self.commands:
                label = " / ".join(cmd.key).replace("&", "&&")
                remove.addAction(label).triggered.connect(lambda checked, c=cmd: self._delete(c))
        menu.addSeparator()
        menu.addAction("Import JSON…", self._import)
        menu.addAction("Export JSON…", self._export)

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

    def choose(self, cmd: Command):
        values = {}
        for key in cmd.parameters:
            value, ok = QInputDialog.getText(self, cmd.name, key, QLineEdit.EchoMode.Normal)
            if not ok:
                return
            values[key] = value
        self.source = cmd
        self.selected.emit(
            Command(
                cmd.name, cmd.group, render(cmd.body, values), cmd.mode, cmd.ending, cmd.confirm
            )
        )

    def save(self, draft: Command):
        dialog = QDialog(self)
        dialog.setWindowTitle("Save command")
        form = QFormLayout(dialog)
        group = QComboBox()
        group.setEditable(True)
        group.addItems(sorted({"General", *(cmd.group for cmd in self.commands)}))
        group.setCurrentText(self.source.group if self.source else "General")
        name = QLineEdit(self.source.name if self.source else "")
        name.setMaxLength(64)
        form.addRow("Group", group)
        form.addRow("Name", name)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)

        def submit():
            cmd = Command(
                name.text().strip(),
                group.currentText().strip(),
                draft.body,
                draft.mode,
                draft.ending,
                draft.confirm,
            )
            others = [item for item in self.commands if item.key != cmd.key]
            if len(others) < len(self.commands) and not self._ask("Replace the existing command?"):
                return
            if self._store([*others, cmd]):
                self.source = cmd

        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.accepted.connect(submit)
        dialog.open()
        name.setFocus()

    def _delete(self, cmd):
        if self._ask(f"Delete {cmd.group} / {cmd.name}?"):
            self._store([item for item in self.commands if item != cmd])
            self.source = None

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
        self.library.setText("Commands")
        self.library.setToolTip("Select a template to fill the editor, or save with ${name}")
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
                self.source = None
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
