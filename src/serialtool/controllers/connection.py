"""Serialize scans and preserve the current session across port list updates."""

from serialtool.core.models import ConnectionState


class ConnectionController:
    def __init__(self, service):
        self.service = service
        self.scanning = False
        self.last_ports = None

    async def scan(self, auto=False):
        if self.scanning:
            return None
        self.scanning = True
        try:
            ports = await self.service.available_ports()
            if not auto or self.last_ports != ports:
                return ports
        finally:
            self.scanning = False

    async def connect(self, config, directory, *, record_logs, capture_raw):
        if self.service.state == ConnectionState.DISCONNECTED:
            config.validate()
            await self.service.connect(
                config, directory, record_logs=record_logs, capture_raw=capture_raw
            )

    async def disconnect(self):
        if self.service.state == ConnectionState.CONNECTED:
            await self.service.disconnect()
