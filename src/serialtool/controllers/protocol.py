"""Own the live decoder and its idle timeout independently of the configuration UI."""

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal

from serialtool.core.binary import BinaryParser, Protocol


class ProtocolController(QObject):
    recovered = pyqtSignal(object)
    refreshed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.active = False
        self.parser = BinaryParser(Protocol())
        self.idle = QTimer(self)
        self.idle.setSingleShot(True)
        self.idle.setTimerType(Qt.TimerType.PreciseTimer)
        self.idle.timeout.connect(self._expire)

    def configure(self, cfg, active):
        self.idle.stop()
        self.active = active
        self.parser = BinaryParser(cfg)
        self.refreshed.emit()

    def load(self, settings):
        try:
            cfg = Protocol.from_json(
                settings.value("binary/config", Protocol().to_json(), type=str)
            )
        except ValueError:
            self.configure(Protocol(), False)
            return False
        self.configure(cfg, settings.value("binary/enabled", False, type=bool))
        return True

    def apply(self, settings, cfg, active):
        settings.setValue("binary/config", cfg.to_json())
        settings.setValue("binary/enabled", active)
        settings.check_saved()
        self.configure(cfg, active)

    def start_session(self):
        self.idle.stop()
        self.parser = BinaryParser(self.parser.protocol)
        self.refreshed.emit()

    def feed(self, data):
        points = self.parser.feed(data)
        timeout = self.parser.protocol.idle_ms
        if self.parser.pending and timeout:
            self.idle.start(timeout)
        else:
            self.idle.stop()
        return points

    def _expire(self):
        self.idle.stop()
        points = self.parser.finish()
        if points:
            self.recovered.emit(points)
        self.refreshed.emit()

    def finish(self):
        if self.active:
            self._expire()
