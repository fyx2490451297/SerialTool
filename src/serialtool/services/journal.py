import asyncio
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO
from uuid import uuid4

from serialtool.core.codec import DisplayDecoder, visible_controls
from serialtool.core.models import SerialConfig, SerialToolError


def timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


@dataclass
class _LogStream:
    encoding: str
    decoder: DisplayDecoder
    recorded_at: str


class SessionJournal:
    """Write timestamped UART text off the Qt thread, across serial read boundaries."""

    def __init__(self) -> None:
        self.path: Path | None = None
        self._file: TextIO | None = None
        self._lock = asyncio.Lock()
        self._streams: dict[str, _LogStream] = {}
        self._active_direction: str | None = None

    async def start(self, directory: Path, config: SerialConfig) -> Path:
        async with self._lock:
            if self._file is not None:
                raise SerialToolError("Log session is already open.")
            name = f"session_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:8]}.txt"
            path = directory / name
            header = (
                "SerialTool UART log\n"
                f"Started: {timestamp()}\n"
                f"Port: {config.port} | Baud rate: {config.baudrate} | "
                f"Data bits: {config.bytesize} | Parity: {config.parity} | "
                f"Stop bits: {config.stopbits:g} | Flow control: {config.flow_control}\n\n"
            )
            try:
                await asyncio.to_thread(self._open, path, header)
            except OSError as exc:
                raise SerialToolError(f"Cannot create log {path}: {exc}") from exc
            self.path = path
            return path

    def _open(self, path: Path, header: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("x", encoding="utf-8", newline="\n")
        try:
            stream.write(header)
            stream.flush()
        except OSError:
            stream.close()
            raise
        self._file = stream
        self._streams.clear()
        self._active_direction = None

    async def record(self, direction: str, data: bytes, encoding: str, recorded_at: str) -> None:
        async with self._lock:
            if self._file is None:
                raise SerialToolError("Log session is not open.")
            try:
                await asyncio.to_thread(self._append, direction, data, encoding, recorded_at)
            except OSError as exc:
                raise SerialToolError(f"Log write failed {self.path}: {exc}") from exc

    def _append(self, direction: str, data: bytes, encoding: str, recorded_at: str) -> None:
        if self._file is None:
            raise SerialToolError("Log session is not open.")
        state = self._streams.get(direction)
        if state is not None and state.encoding != encoding:
            self._write_text(direction, state.decoder.decode(b"", final=True), state.recorded_at)
            state = None
        if state is None:
            state = _LogStream(encoding, DisplayDecoder(encoding), recorded_at)
            self._streams[direction] = state
        state.recorded_at = recorded_at
        self._write_text(direction, state.decoder.decode(data), recorded_at)
        self._file.flush()

    def _write_text(self, direction: str, text: str, recorded_at: str) -> None:
        if self._file is None:
            raise SerialToolError("Log session is not open.")
        for line in text.splitlines(keepends=True):
            if self._active_direction != direction:
                if self._active_direction is not None:
                    self._file.write("\n")
                self._file.write(f"[{recorded_at}] {direction}  ")
            self._file.write(visible_controls(line))
            self._active_direction = None if line.endswith("\n") else direction

    async def close(self) -> None:
        async with self._lock:
            if self._file is None:
                return
            try:
                await asyncio.to_thread(self._close)
            except OSError as exc:
                raise SerialToolError(f"Log close failed {self.path}: {exc}") from exc

    def _close(self) -> None:
        stream = self._file
        if stream is not None:
            try:
                for direction, state in self._streams.items():
                    self._write_text(
                        direction, state.decoder.decode(b"", final=True), state.recorded_at
                    )
                if self._active_direction is not None:
                    stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            finally:
                self._file = None
                stream.close()
