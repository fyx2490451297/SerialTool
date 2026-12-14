"""Coordinate TXT/RAW transitions. UI preferences are not recording state."""

from PyQt6.QtCore import QObject, pyqtSignal

from serialtool.core.models import ConnectionState


class RecordingController(QObject):
    changed = pyqtSignal()
    settled = pyqtSignal(bool, bool)

    def __init__(self, service, spawn, directory):
        super().__init__()
        self.service = service
        self.spawn = spawn
        self.directory = directory
        self.pending = False
        self.closed = False

    @property
    def ready(self):
        return (
            self.service.state in (ConnectionState.CONNECTED, ConnectionState.DISCONNECTED)
            and not self.closed
            and not self.pending
        )

    def request(self, raw, enabled):
        if self.ready and self.service.state == ConnectionState.CONNECTED:
            self.pending = True
            self.spawn(self._change(raw, enabled))
        self.changed.emit()

    async def _change(self, raw, enabled):
        try:
            operation = self.service.set_capture if raw else self.service.set_recording
            await operation(enabled, self.directory)
        finally:
            self.pending = False
            self.settled.emit(raw, self.service.capturing if raw else self.service.recording)
            self.changed.emit()
