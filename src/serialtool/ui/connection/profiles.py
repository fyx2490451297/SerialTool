"""Project-scoped preferences. Default keeps the original unprefixed keys."""

from uuid import uuid4

from PyQt6.QtCore import QSettings, QSignalBlocker, pyqtSignal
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

    def __init__(self, settings: QSettings):
        super().__init__()
        self.store = settings
        self.combo = QComboBox()
        self.combo.setMinimumContentsLength(8)
        self.combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.combo.setToolTip("Active project · disconnect to switch")
        self.combo.addItem("Default", "")
        settings.beginGroup("projects")
        try:
            for key in settings.childGroups():
                name = settings.value(f"{key}/name", "", type=str)
                if name:
                    self.combo.addItem(name, key)
        finally:
            settings.endGroup()
        selected = settings.value("active_project", "", type=str)
        self.current = selected if self.combo.findData(selected) >= 0 else ""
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

    def select(self, key):
        self.current = key
        self.store.setValue("active_project", key)
        with QSignalBlocker(self.combo):
            self.combo.setCurrentIndex(self.combo.findData(key))
        self.delete.setEnabled(bool(key))

    def create(self):
        name, ok = QInputDialog.getText(self, "New project", "Name for a blank project")
        if not ok:
            return
        name = name.strip()
        if (
            not name
            or len(name) > 48
            or not name.isprintable()
            or any(
                self.combo.itemText(i).casefold() == name.casefold()
                for i in range(self.combo.count())
            )
        ):
            QMessageBox.warning(self, "Project", "Enter a unique name (1–48 characters).")
            return
        key = uuid4().hex
        self.store.setValue(f"projects/{key}/name", name)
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
            self.combo.removeItem(self.combo.findData(key))
            self.store.remove(f"projects/{key}")
            self.sync()

    def _key(self, key):
        return f"projects/{self.current}/{key}" if self.current else key

    def value(self, key, default, **kwargs):
        return self.store.value(self._key(key), default, **kwargs)

    def setValue(self, key, value):
        self.store.setValue(self._key(key), value)

    def status(self):
        return self.store.status()

    def sync(self):
        self.store.sync()

    def check_saved(self):
        self.sync()
        if self.status() != QSettings.Status.NoError:
            raise SerialToolError("Cannot save project settings.")
