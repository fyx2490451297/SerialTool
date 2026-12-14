"""Create or edit a command without changing the terminal draft."""

from dataclasses import replace

from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QInputDialog,
    QLineEdit,
    QPlainTextEdit,
)

from serialtool.core.commands import Command, render
from serialtool.ui.common.widgets import make_combo


def resolve(parent, cmd: Command) -> Command | None:
    values = {}
    for key in cmd.parameters:
        value, ok = QInputDialog.getText(parent, cmd.name, key)
        if not ok:
            return None
        values[key] = value
    return replace(cmd, body=render(cmd.body, values))


class CommandDialog(QDialog):
    def __init__(self, parent, draft: Command, groups: set[str], submit):
        super().__init__(parent)
        self.submit = submit
        self.setWindowTitle("Edit command" if draft.name else "New command")
        self.resize(420, 350)
        form = QFormLayout(self)
        self.name = QLineEdit(draft.name)
        self.name.setMaxLength(64)
        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.addItems(sorted(groups | {"General"}))
        self.group.setCurrentText(draft.group or "General")
        self.body = QPlainTextEdit()
        self.body.setPlainText(draft.body)
        self.body.setPlaceholderText("Enter a command, e.g. GET ${key}")
        self.mode = make_combo([("Text", "text"), ("HEX", "hex")])
        self.ending = make_combo(
            [("No ending", "none"), ("LF", "lf"), ("CRLF", "crlf"), ("CR", "cr")]
        )
        self.mode.setCurrentIndex(self.mode.findData(draft.mode))
        self.ending.setCurrentIndex(self.ending.findData(draft.ending))
        self.confirm = QCheckBox("Confirm before sending")
        self.confirm.setChecked(draft.confirm)
        form.addRow("Name", self.name)
        form.addRow("Group", self.group)
        form.addRow("Command", self.body)
        form.addRow("Format", self.mode)
        form.addRow("Ending", self.ending)
        form.addRow("", self.confirm)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def command(self):
        return Command(
            self.name.text().strip(),
            self.group.currentText().strip(),
            self.body.toPlainText(),
            self.mode.currentData(),
            self.ending.currentData(),
            self.confirm.isChecked(),
        )

    def accept(self):
        if self.submit(self.command()):
            super().accept()
