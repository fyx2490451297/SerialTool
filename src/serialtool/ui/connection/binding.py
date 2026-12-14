from PyQt6.QtCore import QTimer

from serialtool.controllers.connection import ConnectionController
from serialtool.core.models import ConnectionState, SerialToolError


class ConnectionBinding:
    """Port list presentation and user-initiated connect/disconnect."""

    def __init__(self, connection, service, tx, recording, tasks, save, notice):
        self.connection = connection
        self.service = service
        self.tx = tx
        self.recording = recording
        self.tasks = tasks
        self.save = save
        self.notice = notice
        self.controller = ConnectionController(service)
        self.connection.refresh_button.clicked.connect(
            lambda: self.tasks.spawn(self.refresh_ports())
        )
        self.connection.connect_button.clicked.connect(
            lambda: self.tasks.spawn(self.toggle_connection())
        )
        self._scan_timer = QTimer(connection)
        self._scan_timer.timeout.connect(lambda: self.tasks.spawn(self.refresh_ports(auto=True)))
        self._scan_timer.start(2000)
        QTimer.singleShot(0, lambda: self.tasks.spawn(self.refresh_ports()))

    def stop(self):
        self._scan_timer.stop()

    def reload(self):
        self.controller.last_ports = None
        self.tasks.spawn(self.refresh_ports())

    def apply_state(self, connected, disconnected):
        for control in self.connection.connection_controls:
            control.setEnabled(disconnected and not self.tasks.closing)
        self.connection.connect_button.setEnabled(
            (connected or disconnected) and not self.tasks.closing
        )
        self.connection.connect_button.setText("Disconnect" if connected else "Connect")
        self.connection.connect_button.setObjectName("danger" if connected else "primary")
        self.connection.connect_button.style().unpolish(self.connection.connect_button)
        self.connection.connect_button.style().polish(self.connection.connect_button)

    async def refresh_ports(self, auto: bool = False) -> None:
        if (
            self.controller.scanning
            or self.tasks.closing
            or self.connection.port_combo.view().isVisible()
        ):
            return
        if not auto:
            self.connection.refresh_button.setEnabled(False)
        try:
            ports = await self.controller.scan(auto)
            if self.tasks.closing or self.connection.port_combo.view().isVisible():
                return
            if ports is None:
                return
            self.controller.last_ports = ports
            self.connection.show_ports(ports)
            if self.service.state == ConnectionState.DISCONNECTED:
                self.notice(
                    f"Found {len(ports)} port(s) · select one, then connect"
                    if ports
                    else "No ports found · waiting for a device"
                )
        except SerialToolError as exc:
            if not auto:
                raise
            self.notice(str(exc), 3000)
        finally:
            self.connection.refresh_button.setEnabled(
                self.service.state == ConnectionState.DISCONNECTED and not self.tasks.closing
            )

    async def toggle_connection(self) -> None:
        if self.service.state == ConnectionState.CONNECTED:
            self.tx.stop_repeat()
            await self.controller.disconnect()
        elif self.service.state == ConnectionState.DISCONNECTED:
            config = self.connection.config()
            self.save()
            await self.controller.connect(
                config,
                self.recording.directory,
                record_logs=self.connection.recording_checkbox.isChecked(),
                capture_raw=self.connection.raw_checkbox.isChecked(),
            )
