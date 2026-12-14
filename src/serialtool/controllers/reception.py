"""Process live or recorded chunks without any widget or hardware dependency."""

from datetime import datetime

from PyQt6.QtCore import QObject, pyqtSignal

from serialtool.controllers.protocol import ProtocolController
from serialtool.core.plot.parser import PlotStreamParser


class ReceptionController(QObject):
    points = pyqtSignal(object, float)
    boundary = pyqtSignal(str)
    display = pyqtSignal(str, bytes, str)

    def __init__(self, capturing):
        super().__init__()
        self.capturing = capturing
        self.protocol = ProtocolController()
        self.protocol.recovered.connect(self._append_recovered)
        self._plot_parser = PlotStreamParser()
        self._plot_gap = False
        self._last_host_ms = 0.0
        self.reset_counts()

    def reset_counts(self):
        self.rx_bytes = self.tx_bytes = self.last_rx = 0

    def reset_source(self, encoding):
        self._plot_parser.reset(encoding)
        self._plot_gap = False

    def change_encoding(self, encoding):
        self._plot_parser.reset(encoding, keep_frame=True)

    def start_session(self, encoding):
        self.protocol.start_session()
        self.reset_source(encoding)
        self.reset_counts()

    def finish(self, encoding):
        self.protocol.finish()
        self._append_recovered(self._plot_parser.flush())
        self.reset_source(encoding)

    def _append_recovered(self, points):
        if points and self.capturing() and not self._plot_gap:
            self.points.emit(points, self._last_host_ms)

    def feed(self, direction: str, data: bytes, recorded_at: str) -> None:
        if direction == "RX":
            self.rx_bytes += len(data)
            # Inspect all binary RX, even when background plot rendering is disabled.
            binary = self.protocol.feed(data) if self.protocol.active else None
            if self.capturing():
                if self._plot_gap:
                    self.boundary.emit("capture resumed")
                    self._plot_gap = False
                self._last_host_ms = datetime.fromisoformat(recorded_at).timestamp() * 1000
                points = binary if binary is not None else self._plot_parser.feed(data)
                if points:
                    self.points.emit(points, self._last_host_ms)
            elif not self._plot_gap:
                self._plot_parser.reset(keep_frame=True)
                self._plot_gap = True
        else:
            self.tx_bytes += len(data)
        self.display.emit(direction, data, recorded_at)
