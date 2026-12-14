import asyncio
from pathlib import Path

from PyQt6.QtCore import QSignalBlocker, QUrl
from PyQt6.QtGui import (
    QDesktopServices,
)
from PyQt6.QtWidgets import (
    QFileDialog,
)

from serialtool.core.models import (
    SerialToolError,
)


class RecordingBinding:
    def __init__(self, controller, connection, theme, spawn, save, message, report):
        self.controller = controller
        self.connection = connection
        self.service = controller.service
        self._theme = theme
        self._log_path = None
        self.message = message
        self.report = report
        self.save = save
        connection.recording_checkbox.toggled.connect(lambda on: controller.request(False, on))
        connection.raw_checkbox.toggled.connect(lambda on: controller.request(True, on))
        connection.choose_directory_button.clicked.connect(self._choose_log_directory)
        connection.open_directory.clicked.connect(lambda: spawn(self._open_log_directory()))
        self.service.journal_started.connect(self._on_journal_started)
        self.service.capture_changed.connect(self._capture_changed)
        self.service.recording_changed.connect(lambda _: self.refresh())
        controller.changed.connect(self.refresh)
        controller.settled.connect(self.settle)

    def apply_theme(self, theme):
        self._theme = theme
        self.refresh()

    def reset(self):
        self.connection.recording_checkbox.setChecked(False)
        self.connection.raw_checkbox.setChecked(False)
        self._log_path = None
        self.connection.log_label.setText("No log file yet")
        self.connection.log_label.setToolTip("")
        self.connection.capture_label.hide()
        self.connection.capture_label.setText("")
        self.connection.capture_label.setToolTip("")

    def _on_journal_started(self, path: str) -> None:
        self._log_path = Path(path)
        self.connection.log_label.setText(self._log_path.name)
        self.connection.log_label.setToolTip(path)
        self.message(f"Log: {path}")

    def _capture_changed(self, active: bool) -> None:
        if active:
            path = self.service.capture_path
            self.connection.capture_label.setText(path.name)
            self.connection.capture_label.setToolTip(str(path))
            self.connection.capture_label.show()
            self.message(f"Raw capture: {path}")
        self.refresh()

    def settle(self, raw, enabled):
        checkbox = self.connection.raw_checkbox if raw else self.connection.recording_checkbox
        with QSignalBlocker(checkbox):
            checkbox.setChecked(enabled)

    def refresh(self):
        ready = self.controller.ready
        self.connection.recording_checkbox.setEnabled(ready)
        self.connection.raw_checkbox.setEnabled(ready)
        self.connection.choose_directory_button.setEnabled(
            ready and not self.service.recording and not self.service.capturing
        )
        if self.controller.pending:
            text, bg, fg = "● Switching...", self._theme.rec_ready_bg, self._theme.rec_ready_fg
        elif self.service.recording or self.service.capturing:
            kinds = [
                name
                for name, on in (("TXT", self.service.recording), ("RAW", self.service.capturing))
                if on
            ]
            text, bg, fg = "● " + " + ".join(kinds), self._theme.rec_on_bg, self._theme.rec_on_fg
        elif (
            self.connection.recording_checkbox.isChecked()
            or self.connection.raw_checkbox.isChecked()
        ):
            text, bg, fg = "● Ready", self._theme.rec_ready_bg, self._theme.rec_ready_fg
        else:
            text, bg, fg = "● Off", self._theme.rec_off_bg, self._theme.rec_off_fg
        self.connection.recording_status.setText(text)
        self.connection.recording_status.setStyleSheet(f"background: {bg}; color: {fg};")

    def _choose_log_directory(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self.connection, "Choose log folder", str(self.controller.directory)
        )
        if path:
            self.controller.directory = Path(path)
            self.connection.directory_label.setText(path)
            self.connection.directory_label.setToolTip(path)
            try:
                self.save()
            except SerialToolError as exc:
                self.report(str(exc))

    async def _open_log_directory(self) -> None:
        directory = self._log_path.parent if self._log_path else self.controller.directory
        await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory))):
            raise SerialToolError(f"Cannot open folder: {directory}")
