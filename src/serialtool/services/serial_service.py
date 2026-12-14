import asyncio
import sqlite3
from pathlib import Path

import serial
from PyQt6.QtCore import QObject, pyqtSignal
from serial.tools import list_ports

from serialtool.core.models import ConnectionState, SerialConfig, SerialToolError
from serialtool.services.capture import RawCapture
from serialtool.services.journal import SessionJournal, timestamp


class SerialService(QObject):
    state_changed = pyqtSignal(str)
    data_received = pyqtSignal(str, bytes, str)
    rx_backlog = pyqtSignal(int)
    error_occurred = pyqtSignal(str)
    journal_started = pyqtSignal(str)
    capture_changed = pyqtSignal(bool)
    recording_changed = pyqtSignal(bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.state = ConnectionState.DISCONNECTED
        self.encoding = "utf-8"
        self.recording = False
        self._config: SerialConfig | None = None
        self._serial: serial.SerialBase | None = None
        self._capture: RawCapture | None = None
        self.capture_path: Path | None = None
        self._journal = SessionJournal()
        self._reader: asyncio.Task[None] | None = None
        self._recovery: asyncio.Task[None] | None = None
        self._lifecycle = asyncio.Lock()
        self._recording_lock = asyncio.Lock()
        self._stop = asyncio.Event()

    @staticmethod
    async def available_ports() -> list[tuple[str, str]]:
        def enumerate_ports() -> list[tuple[str, str]]:
            result = []
            for port in list_ports.comports():
                description = port.description or "Serial device"
                vid, pid = getattr(port, "vid", None), getattr(port, "pid", None)
                if vid is not None and pid is not None:
                    description += f" · VID:{vid:04X} PID:{pid:04X}"
                result.append((port.device, description))
            return sorted(result)

        try:
            return await asyncio.to_thread(enumerate_ports)
        except OSError as exc:
            raise SerialToolError(f"Failed to enumerate ports: {exc}") from exc

    def _set_state(self, state: ConnectionState) -> None:
        self.state = state
        self.state_changed.emit(state.value)

    async def connect(
        self,
        config: SerialConfig,
        log_directory: Path,
        *,
        record_logs: bool = False,
        capture_raw: bool = False,
    ) -> None:
        config.validate()
        async with self._lifecycle:
            if self.state != ConnectionState.DISCONNECTED:
                raise SerialToolError("Disconnect the current port first.")
            self._set_state(ConnectionState.CONNECTING)
            try:
                self._serial = await asyncio.to_thread(
                    serial.Serial,
                    config.port,
                    baudrate=config.baudrate,
                    bytesize=config.bytesize,
                    parity=config.parity,
                    stopbits=config.stopbits,
                    rtscts=config.flow_control == "rtscts",
                    xonxoff=config.flow_control == "xonxoff",
                    timeout=0.05,
                    write_timeout=2,
                )
                self._config = config
                if record_logs:
                    await self._start_recording(log_directory)
                if capture_raw:
                    await self._change_capture(True, log_directory)
            except (OSError, ValueError, SerialToolError) as exc:
                await self._close_resources()
                self._set_state(ConnectionState.DISCONNECTED)
                raise SerialToolError(f"Connection failed: {exc}") from exc
            self._stop.clear()
            self._set_state(ConnectionState.CONNECTED)
            self._reader = asyncio.create_task(self._read_loop(), name="serial-reader")

    async def disconnect(self) -> None:
        async with self._lifecycle:
            if self.state == ConnectionState.DISCONNECTED:
                return
            self._set_state(ConnectionState.DISCONNECTING)
            self._stop.set()
            if self._reader is not None:
                await self._reader
                self._reader = None
            await self._close_resources()
            self._set_state(ConnectionState.DISCONNECTED)

    async def set_recording(self, enabled: bool, log_directory: Path) -> None:
        async with self._lifecycle:
            if self.state != ConnectionState.CONNECTED or self._stop.is_set():
                raise SerialToolError("Connect to a port before toggling logging.")
            if enabled == self.recording:
                return
            if enabled:
                await self._start_recording(log_directory)
            else:
                await self._stop_recording()

    async def _start_recording(self, log_directory: Path) -> None:
        async with self._recording_lock:
            if self._config is None:
                raise SerialToolError("Serial configuration is not ready; cannot start logging.")
            path = await self._journal.start(log_directory, self._config)
            self.recording = True
            self.journal_started.emit(str(path))
            self.recording_changed.emit(True)

    async def _stop_recording(self) -> None:
        async with self._recording_lock:
            was_recording = self.recording
            self.recording = False
            try:
                await self._journal.close()
            finally:
                if was_recording:
                    self.recording_changed.emit(False)

    @property
    def capturing(self) -> bool:
        return self._capture is not None

    async def set_capture(self, enabled: bool, directory: Path) -> None:
        async with self._lifecycle:
            if self.state != ConnectionState.CONNECTED or self._stop.is_set():
                raise SerialToolError("Connect to a port before toggling raw capture.")
            await self._change_capture(enabled, directory)

    async def _change_capture(self, enabled: bool, directory: Path | None = None) -> None:
        async with self._recording_lock:
            if self.capturing == enabled:
                return
            try:
                if enabled:
                    if self._config is None or directory is None:
                        raise SerialToolError("Missing capture configuration.")
                    self._capture = await asyncio.to_thread(RawCapture, directory, self._config)
                    self.capture_path = self._capture.path
                else:
                    capture, self._capture = self._capture, None
                    if capture is not None:
                        await asyncio.to_thread(capture.close)
            except (sqlite3.Error, OSError) as exc:
                raise SerialToolError(f"Raw capture failed: {exc}") from exc
            finally:
                self.capture_changed.emit(self.capturing)

    async def _record_data(self, direction: str, data: bytes, recorded_at: str) -> None:
        async with self._recording_lock:
            if self._capture is not None:
                try:
                    await asyncio.to_thread(self._capture.write, direction, data, recorded_at)
                except (OSError, sqlite3.Error) as exc:
                    raise SerialToolError(f"Raw capture write failed: {exc}") from exc
            if self.recording:
                await self._journal.record(direction, data, self.encoding, recorded_at)

    async def _close_resources(self) -> None:
        connection, self._serial = self._serial, None
        self._config = None
        if connection is not None:
            try:
                await asyncio.to_thread(connection.close)
            except OSError as exc:
                self.error_occurred.emit(f"Failed to close port: {exc}")
        try:
            await self._change_capture(False)
        except SerialToolError as exc:
            self.error_occurred.emit(str(exc))
        try:
            await self._stop_recording()
        except SerialToolError as exc:
            self.error_occurred.emit(str(exc))

    async def send(self, data: bytes) -> None:
        async with self._lifecycle:
            if (
                self.state != ConnectionState.CONNECTED
                or self._serial is None
                or self._stop.is_set()
            ):
                raise SerialToolError("Port is not connected.")
            if not data:
                raise SerialToolError("Payload cannot be empty.")
            written = 0
            try:
                while written < len(data):
                    count = await asyncio.to_thread(self._serial.write, data[written:])
                    if not count:
                        raise SerialToolError("Serial write made no progress.")
                    chunk = data[written : written + count]
                    written += count
                    recorded_at = timestamp()
                    await self._record_data("TX", chunk, recorded_at)
                    self.data_received.emit("TX", chunk, recorded_at)
            except (OSError, ValueError, SerialToolError) as exc:
                self._schedule_disconnect()
                raise SerialToolError(
                    f"Send failed ({written}/{len(data)} bytes confirmed written): {exc}. "
                    "After a write timeout the device may have received partial data; "
                    "do not blindly resend."
                ) from exc

    async def _read_loop(self) -> None:
        connection = self._serial
        if connection is None:
            return
        warned = False
        try:
            while not self._stop.is_set():
                waiting, data = await asyncio.to_thread(self._read_chunk, connection)
                if waiting >= 32768 and not warned:
                    self.rx_backlog.emit(waiting)
                    warned = True
                elif waiting < 8192:
                    warned = False
                if data:
                    recorded_at = timestamp()
                    await self._record_data("RX", data, recorded_at)
                    self.data_received.emit("RX", data, recorded_at)
        except (OSError, ValueError, SerialToolError) as exc:
            self.error_occurred.emit(f"Receive interrupted: {exc}")
            self._schedule_disconnect()

    @staticmethod
    def _read_chunk(connection: serial.SerialBase) -> tuple[int, bytes]:
        waiting = connection.in_waiting
        return waiting, connection.read(min(max(waiting, 1), 65536))

    def _schedule_disconnect(self) -> None:
        self._stop.set()
        if self._recovery is None or self._recovery.done():
            self._recovery = asyncio.create_task(self.disconnect(), name="serial-recovery")

    async def shutdown(self) -> None:
        await self.disconnect()
        if self._recovery is not None:
            await self._recovery
