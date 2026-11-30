import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from typing import TextIO
from uuid import uuid4

from serialtool.core.models import SerialConfig, SerialToolError


def timestamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


class SessionJournal:
    """Serialize file operations off the Qt thread; preserve every raw byte."""

    def __init__(self) -> None:
        self.path: Path | None = None
        self._file: TextIO | None = None
        self._lock = asyncio.Lock()

    async def start(self, directory: Path, config: SerialConfig) -> Path:
        async with self._lock:
            if self._file is not None:
                raise SerialToolError("Log session is already open.")
            name = f"session_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:8]}.jsonl"
            path = directory / name
            header = {
                "type": "session",
                "version": 1,
                "timestamp": timestamp(),
                "config": config.metadata(),
            }
            try:
                await asyncio.to_thread(self._open, path, header)
            except OSError as exc:
                raise SerialToolError(f"Cannot create log {path}: {exc}") from exc
            self.path = path
            return path

    def _open(self, path: Path, header: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        stream = path.open("x", encoding="utf-8", newline="\n")
        try:
            stream.write(json.dumps(header, ensure_ascii=False) + "\n")
            stream.flush()
        except OSError:
            stream.close()
            raise
        self._file = stream

    async def record(self, direction: str, data: bytes, encoding: str, recorded_at: str) -> None:
        record = {
            "type": "data",
            "timestamp": recorded_at,
            "direction": direction,
            "size": len(data),
            "hex": data.hex(" ").upper(),
            "text": data.decode(encoding, errors="replace"),
            "encoding": encoding,
        }
        async with self._lock:
            if self._file is None:
                raise SerialToolError("Log session is not open.")
            try:
                await asyncio.to_thread(self._append, record)
            except OSError as exc:
                raise SerialToolError(f"Log write failed {self.path}: {exc}") from exc

    def _append(self, record: dict) -> None:
        if self._file is None:
            raise SerialToolError("Log session is not open.")
        self._file.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._file.flush()

    async def close(self) -> None:
        async with self._lock:
            if self._file is None:
                return
            try:
                await asyncio.to_thread(self._close)
            except OSError as exc:
                raise SerialToolError(f"Log close failed {self.path}: {exc}") from exc

    def _close(self) -> None:
        stream, self._file = self._file, None
        if stream is not None:
            try:
                stream.flush()
                os.fsync(stream.fileno())
            finally:
                stream.close()
