import asyncio
import sqlite3

import pytest

from serialtool.core.models import ConnectionState, SerialConfig, SerialToolError
from serialtool.services.serial_service import SerialService


def read_records(path):
    db = sqlite3.connect(path)
    try:
        return db.execute(
            "SELECT direction, recorded_at, payload FROM chunks ORDER BY id"
        ).fetchall()
    finally:
        db.close()


async def test_capture_exact_bytes_with_txt_and_live_toggle(tmp_path, serial_port):
    s = SerialService()
    seen = []
    ready = asyncio.Event()
    raw = bytes(range(256)) + b"\xff\x00\r\n\xf0\x9f"

    def received(direction, data, stamp):
        seen.append((direction, stamp, data))
        if b"".join(row[2] for row in seen if row[0] == "RX") == raw:
            ready.set()

    s.data_received.connect(received)
    try:
        await s.connect(SerialConfig("COM3"), tmp_path, record_logs=True)
        await s.send(b"before")
        assert not s.capturing
        seen.clear()
        await s.set_capture(True, tmp_path)
        path = s.capture_path
        await s.send(raw)
        serial_port.feed(raw)
        await asyncio.wait_for(ready.wait(), 3)
        await s.set_capture(False, tmp_path)
        expected = seen.copy()
        assert s.recording and not s.capturing
        await s.send(b"after")
        assert read_records(path) == expected
        await s.set_capture(True, tmp_path)
        assert s.capture_path != path
        await s.set_recording(False, tmp_path)
        assert s.capturing
        await s.send(b"\x00\xff")
    finally:
        await s.shutdown()
    assert read_records(s.capture_path) == [seen[-1]]
    assert not s.capturing
    text = next(tmp_path.glob("*.txt")).read_text(encoding="utf-8")
    assert "before" in text and "after" in text


async def test_capture_only_and_failure_disconnect(tmp_path, serial_port, monkeypatch):
    s = SerialService()
    try:
        await s.connect(SerialConfig("COM3"), tmp_path, capture_raw=True)
        assert s.capturing and not s.recording
        assert not list(tmp_path.glob("*.txt"))

        def fail(*args):
            raise sqlite3.OperationalError("disk full")

        monkeypatch.setattr(s._capture, "write", fail)
        with pytest.raises(SerialToolError, match="disk full"):
            await s.send(b"test")
    finally:
        await s.shutdown()
    assert s.state == ConnectionState.DISCONNECTED


async def test_capture_creation_failure(tmp_path, serial_port):
    s = SerialService()
    bad = tmp_path / "file"
    bad.write_text("occupied")
    with pytest.raises(SerialToolError):
        await s.connect(SerialConfig("COM3"), bad, capture_raw=True)
    assert s.state == ConnectionState.DISCONNECTED
    try:
        await s.connect(SerialConfig("COM3"), tmp_path)
        with pytest.raises(SerialToolError):
            await s.set_capture(True, bad)
        assert not s.capturing and s.state == ConnectionState.CONNECTED
    finally:
        await s.shutdown()


async def test_capture_stop_waits_for_pending_write(tmp_path, serial_port, monkeypatch):
    import threading

    s = SerialService()
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    resume = threading.Event()
    try:
        await s.connect(SerialConfig("COM3"), tmp_path, capture_raw=True)
        original = s._capture.write

        def delayed(*args):
            loop.call_soon_threadsafe(started.set)
            assert resume.wait(3)
            original(*args)

        monkeypatch.setattr(s._capture, "write", delayed)
        serial_port.feed(b"X")
        await asyncio.wait_for(started.wait(), 3)
        stop = asyncio.create_task(s.set_capture(False, tmp_path))
        await asyncio.sleep(0)
        assert not stop.done()
        resume.set()
        await asyncio.wait_for(stop, 3)
        assert read_records(s.capture_path)[0][2] == b"X"
    finally:
        resume.set()
        await s.shutdown()
