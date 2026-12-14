"""Session-scoped writes. Never retry or queue a second user request."""

from dataclasses import dataclass

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal

from serialtool.core.codec import encode_payload
from serialtool.core.commands import Command
from serialtool.core.models import ConnectionState, SerialToolError


@dataclass(frozen=True)
class Write:
    command: Command
    payload: bytes
    session: int
    interval: int = 0


class TransmissionController(QObject):
    changed = pyqtSignal()
    sent = pyqtSignal(object)

    def __init__(self, service, spawn):
        super().__init__()
        self.service = service
        self.spawn = spawn
        self.session = 0
        self.busy = False
        self.closed = False
        self._repeat: Write | None = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)

    @property
    def repeating(self):
        return self._repeat is not None

    @property
    def available(self):
        return (
            not self.closed
            and not self.busy
            and not self.repeating
            and self.service.state == ConnectionState.CONNECTED
        )

    def reset_session(self):
        self.session += 1
        self.stop_repeat()

    def prepare(self, cmd: Command, encoding: str, interval=0) -> Write:
        if cmd.parameters:
            raise SerialToolError("Unfilled parameters. Load the template from Commands first.")
        if interval and not 50 <= interval <= 3600000:
            raise SerialToolError("Invalid repeat interval.")
        return Write(
            cmd, encode_payload(cmd.body, cmd.mode, encoding, cmd.ending), self.session, interval
        )

    def submit(self, job: Write):
        if not self.available or job.session != self.session:
            return
        if job.interval:
            self._repeat = job
        self._schedule(job)

    def _schedule(self, job):
        self.busy = True
        self.changed.emit()
        self.spawn(self._write(job))

    def _tick(self):
        if self._repeat and not self.busy:
            self._schedule(self._repeat)

    async def _write(self, job):
        try:
            if job.session != self.session or (job.interval and self._repeat is not job):
                return
            await self.service.send(job.payload)
            if job.session == self.session:
                self.sent.emit(job)
            if self._repeat is job:
                self.timer.start(job.interval)
        finally:
            self.busy = False
            if self._repeat is job and not self.timer.isActive():
                self._repeat = None
            self.changed.emit()

    def stop_repeat(self):
        self._repeat = None
        self.timer.stop()
        self.changed.emit()

    def close(self):
        self.closed = True
        self.stop_repeat()
