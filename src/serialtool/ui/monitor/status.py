import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QPushButton, QStatusBar

from serialtool.core.models import ConnectionState
from serialtool.ui.common.widgets import make_label


class SessionStatus(QStatusBar):
    """Session duration, direction counters, rate, and the repeat stop button."""

    def __init__(self, monitor, rx, tx, theme):
        super().__init__()
        self.monitor = monitor
        self.rx = rx
        self._theme = theme
        self._connected_at = None
        monitor.terminal.refreshed.connect(self.update_counters)
        self.stop_repeat = QPushButton("Stop repeat · Esc")
        self.setSizeGripEnabled(True)
        self.duration = make_label("", "muted")
        self.addPermanentWidget(self.duration)
        self.badge = make_label("", "badge")
        self.addPermanentWidget(self.badge)
        self.showMessage("Ready · select a port, then connect")

        self.stop_repeat.setObjectName("danger")
        self.stop_repeat.clicked.connect(tx.stop_repeat)
        self.addPermanentWidget(self.stop_repeat)
        self.stop_repeat.hide()

        self._rate_timer = QTimer(self)
        self._rate_timer.timeout.connect(self.update_rate)
        self._rate_timer.start(1000)

    def stop(self):
        self._rate_timer.stop()

    def apply_theme(self, theme, state):
        self._theme = theme
        self._update_badge_style(state)

    def set_state(self, state):
        connected = state == ConnectionState.CONNECTED
        labels = {
            ConnectionState.DISCONNECTED: "Disconnected",
            ConnectionState.CONNECTING: "Connecting...",
            ConnectionState.CONNECTED: "Connected",
            ConnectionState.DISCONNECTING: "Disconnecting...",
        }
        self.badge.setText(f"●  {labels[state]}")
        self._update_badge_style(state)
        self._connected_at = time.monotonic() if connected else None
        self.duration.setText("00:00:00" if connected else "")
        self.showMessage(labels[state])

    def _update_badge_style(self, state: str) -> None:
        connected = state == ConnectionState.CONNECTED
        disconnected = state == ConnectionState.DISCONNECTED
        color = (
            self._theme.badge_connected
            if connected
            else self._theme.badge_transition
            if not disconnected
            else self._theme.badge_disconnected
        )
        self.badge.setStyleSheet(f"color: {color};")

    def update_counters(self) -> None:
        self.monitor.rx_label.setText(f"RX  {self.rx.rx_bytes:,} B")
        self.monitor.tx_label.setText(f"TX  {self.rx.tx_bytes:,} B")

    def update_rate(self) -> None:
        if self._connected_at is not None:
            elapsed = int(time.monotonic() - self._connected_at)
            hours, seconds = divmod(elapsed, 3600)
            minutes, seconds = divmod(seconds, 60)
            self.duration.setText(f"{hours:02}:{minutes:02}:{seconds:02}")
        self.monitor.rate_label.setText(f"{self.rx.rx_bytes - self.rx.last_rx:,} B/s")
        self.rx.last_rx = self.rx.rx_bytes
