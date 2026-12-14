"""Project-scoped preferences. Default keeps the original unprefixed keys."""

from PyQt6.QtCore import QSignalBlocker, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QWidget,
)

from serialtool.core.models import SerialToolError


class Profiles(QWidget):
    requested = pyqtSignal(str)

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.combo = QComboBox()
        self.combo.setMinimumContentsLength(8)
        self.combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo.setToolTip("Active project · disconnect to switch")
        self.combo.addItem("Default", "")
        for key, name in settings.names.items():
            self.combo.addItem(name, key)
        self.combo.setCurrentIndex(self.combo.findData(self.current))
        self.combo.activated.connect(lambda i: self.requested.emit(self.combo.itemData(i)))
        add = QPushButton("New")
        add.clicked.connect(self.create)
        self.delete = QPushButton("−")
        self.delete.setToolTip("Delete this project's preferences (keeps log files)")
        self.delete.setEnabled(bool(self.current))
        self.delete.clicked.connect(self.remove_project)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.combo, 1)
        layout.addWidget(add)
        layout.addWidget(self.delete)

    @property
    def current(self):
        return self.settings.current

    def refresh(self):
        key = self.current
        with QSignalBlocker(self.combo):
            self.combo.setCurrentIndex(self.combo.findData(key))
        self.delete.setEnabled(bool(key))

    def create(self):
        name, ok = QInputDialog.getText(self, "New project", "Name for a blank project")
        if not ok:
            return
        try:
            key = self.settings.create(name)
        except SerialToolError as exc:
            QMessageBox.warning(self, "Project", str(exc))
            return
        self.combo.addItem(name, key)
        self.requested.emit(key)

    def remove_project(self):
        key = self.current
        if not key:
            return
        buttons = QMessageBox.StandardButton
        if (
            QMessageBox.question(
                self,
                "Delete project",
                "Remove this project and its commands? Log files will be kept.",
                buttons.Yes | buttons.No,
                buttons.No,
            )
            != buttons.Yes
        ):
            return
        self.requested.emit("")
        if not self.current:
            try:
                self.settings.remove(key)
            except SerialToolError as exc:
                QMessageBox.warning(self, "Project", str(exc))
                return
            self.combo.removeItem(self.combo.findData(key))
