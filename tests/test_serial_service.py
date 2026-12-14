import asyncio
from pathlib import Path

import pytest
import serial

from serialtool.core.models import ConnectionState, SerialConfig, SerialToolError
from serialtool.services.serial_service import SerialService


async def wait_until(service, predicate):
    ready = asyncio.Event()

    def check(*args):
        if predicate():
            ready.set()

    service.data_received.connect(check)
    service.state_changed.connect(check)
    try:
        check()
        async with asyncio.timeout(5):
            await ready.wait()
    finally:
        service.data_received.disconnect(check)
        service.state_changed.disconnect(check)


async def test_custom_baud_text_log_and_reconnect(tmp_path, serial_port):
    service = SerialService()
    events = []
    paths = []
    service.data_received.connect(lambda direction, data, stamp: events.append((direction, data)))
    service.journal_started.connect(paths.append)
    payload = "你好，串口！\n".encode() + b"\x00\xff"
    try:
        await service.connect(SerialConfig("COM3", 250000), tmp_path, record_logs=True)
        await service.send(payload)
        serial_port.feed(payload)
        await wait_until(
            service,
            lambda: (
                sum(len(data) for direction, data in events if direction == "RX") == len(payload)
            ),
        )
        await service.disconnect()
        assert service.state == ConnectionState.DISCONNECTED
        contents = await asyncio.to_thread(Path(paths[0]).read_text, encoding="utf-8")
        assert Path(paths[0]).suffix == ".txt"
        for direction in ("RX", "TX"):
            text = "\n".join(
                line.split(f"] {direction}  ", 1)[1]
                for line in contents.splitlines()
                if f"] {direction}  " in line
            )
            assert text == "你好，串口！\n\\x00\ufffd"
        await service.connect(SerialConfig("COM3"), tmp_path, record_logs=True)
        assert paths[0] != paths[1]
    finally:
        await service.shutdown()


async def test_failed_open_and_failed_journal_release_resources(tmp_path, monkeypatch, serial_port):
    service = SerialService()
    original_factory = serial.Serial

    def fail_open(*args, **kwargs):
        raise serial.SerialException("port occupied")

    monkeypatch.setattr(serial, "Serial", fail_open)
    with pytest.raises(SerialToolError, match="port occupied"):
        await service.connect(SerialConfig("COM3"), tmp_path)
    assert service.state == ConnectionState.DISCONNECTED
    assert service._serial is None
    monkeypatch.setattr(serial, "Serial", original_factory)
    occupied = tmp_path / "occupied"
    occupied.write_text("not a directory")
    with pytest.raises(SerialToolError, match="Cannot create log"):
        await service.connect(SerialConfig("COM3"), occupied, record_logs=True)
    assert service._serial is None
    assert service.state == ConnectionState.DISCONNECTED


async def test_partial_writes_are_completed_and_logged(tmp_path, monkeypatch, serial_port):
    port = serial_port
    original_write = port.write
    monkeypatch.setattr(port, "write", lambda data: original_write(data[:2]))
    service = SerialService()
    transmitted = []
    service.data_received.connect(
        lambda direction, data, stamp: transmitted.append(data) if direction == "TX" else None
    )
    try:
        await service.connect(SerialConfig("COM3"), tmp_path, record_logs=True)
        await service.send(b"abcdef")
        assert transmitted == [b"ab", b"cd", b"ef"]
        assert b"".join(transmitted) == b"abcdef"
    finally:
        await service.shutdown()
    assert not port.is_open


async def test_no_progress_disconnects_instead_of_hanging(tmp_path, monkeypatch, serial_port):
    port = serial_port
    monkeypatch.setattr(port, "write", lambda data: 0)
    service = SerialService()
    try:
        await service.connect(SerialConfig("COM3"), tmp_path)
        with pytest.raises(SerialToolError, match="0/3"):
            await service.send(b"abc")
        await wait_until(service, lambda: service.state == ConnectionState.DISCONNECTED)
        assert not port.is_open
    finally:
        await service.shutdown()


async def test_receive_disk_failure_stops_connection(tmp_path, monkeypatch, serial_port):
    service = SerialService()
    errors = []
    service.error_occurred.connect(errors.append)

    def fail(direction, data, encoding, recorded_at):
        if direction == "RX":
            raise OSError("disk full")
        original_append(direction, data, encoding, recorded_at)

    try:
        await service.connect(SerialConfig("COM3"), tmp_path, record_logs=True)
        original_append = service._journal._append
        monkeypatch.setattr(service._journal, "_append", fail)
        await service.send(b"test")
        serial_port.feed(b"test")
        await wait_until(service, lambda: service.state == ConnectionState.DISCONNECTED)
        assert any("disk full" in error for error in errors)
        assert service._serial is None
    finally:
        await service.shutdown()


async def test_idle_disconnect_waits_for_read_and_send_requires_connection(tmp_path, serial_port):
    service = SerialService()
    await service.connect(SerialConfig("COM3"), tmp_path)
    await asyncio.sleep(0.01)
    await service.disconnect()
    assert service._reader is None
    assert service._serial is None
    with pytest.raises(SerialToolError, match="not connected"):
        await service.send(b"test")


async def test_logging_defaults_off_and_live_switch_records_only_enabled_periods(
    tmp_path, serial_port
):
    service = SerialService()
    received = bytearray()
    paths = []
    service.journal_started.connect(paths.append)
    service.data_received.connect(
        lambda direction, data, stamp: received.extend(data) if direction == "RX" else None
    )
    occupied = tmp_path / "occupied"
    occupied.write_text("not a directory")
    try:
        await service.connect(SerialConfig("COM3"), occupied)
        await service.send(b"before")
        serial_port.feed(b"before")
        await wait_until(service, lambda: len(received) == 6)
        assert not service.recording
        assert not paths

        await service.set_recording(True, tmp_path / "logs")
        await service.send(b"recorded")
        serial_port.feed(b"recorded")
        await wait_until(service, lambda: len(received) == 14)
        await service.set_recording(False, tmp_path / "logs")
        await service.send(b"after")
        serial_port.feed(b"after")
        await wait_until(service, lambda: len(received) == 19)

        await service.set_recording(True, tmp_path / "logs")
        await service.send(b"new file")
        serial_port.feed(b"new file")
        await wait_until(service, lambda: len(received) == 27)
        await service.disconnect()
        assert len(paths) == 2
        assert paths[0] != paths[1]
        for path, expected in zip(paths, (b"recorded", b"new file"), strict=True):
            content = await asyncio.to_thread(Path(path).read_text, encoding="utf-8")
            for direction in ("RX", "TX"):
                assert (
                    "".join(
                        line.split(f"] {direction}  ", 1)[1]
                        for line in content.splitlines()
                        if f"] {direction}  " in line
                    )
                    == expected.decode()
                )
    finally:
        await service.shutdown()


async def test_failed_live_logging_enable_keeps_serial_connected(tmp_path, serial_port):
    service = SerialService()
    occupied = tmp_path / "occupied"
    occupied.write_text("not a directory")
    try:
        await service.connect(SerialConfig("COM3"), tmp_path)
        with pytest.raises(SerialToolError, match="Cannot create log"):
            await service.set_recording(True, occupied)
        assert not service.recording
        assert service.state == ConnectionState.CONNECTED
        await service.send(b"still connected")
    finally:
        await service.shutdown()


async def test_disabling_logging_waits_for_inflight_record(tmp_path, monkeypatch, serial_port):
    service = SerialService()
    started = asyncio.Event()
    release = asyncio.Event()
    tasks = []
    try:
        await service.connect(SerialConfig("COM3"), tmp_path, record_logs=True)
        original_record = service._journal.record

        async def delayed_record(*args):
            started.set()
            await release.wait()
            await original_record(*args)

        monkeypatch.setattr(service._journal, "record", delayed_record)
        tasks.append(
            asyncio.create_task(
                service._record_data("RX", b"pending", "2026-11-25T08:53:00.000+08:00")
            )
        )
        async with asyncio.timeout(5):
            await started.wait()
        tasks.append(asyncio.create_task(service.set_recording(False, tmp_path)))
        await asyncio.sleep(0)
        assert not tasks[-1].done()
        release.set()
        await asyncio.gather(*tasks)
        assert not service.recording
        assert service._journal.path is not None
        contents = await asyncio.to_thread(service._journal.path.read_text, encoding="utf-8")
        assert contents.endswith("] RX  pending\n")
    finally:
        release.set()
        if tasks:
            await asyncio.gather(*tasks)
        await service.shutdown()


async def test_backlog_warning_preserves_received_data(tmp_path, serial_port):
    service = SerialService()
    warnings = []
    received = bytearray()
    service.rx_backlog.connect(warnings.append)
    service.data_received.connect(lambda direction, data, stamp: received.extend(data))
    payload = bytes(range(256)) * 400
    try:
        await service.connect(SerialConfig("COM3"), tmp_path)
        serial_port.feed(payload)
        await wait_until(service, lambda: len(received) >= len(payload))
        assert received == payload
        assert len(warnings) == 1 and warnings[0] >= 32768
    finally:
        await service.shutdown()
