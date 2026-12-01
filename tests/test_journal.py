import asyncio

import pytest

from serialtool.core.models import SerialConfig, SerialToolError
from serialtool.services.journal import SessionJournal, timestamp


async def test_timestamped_text_and_concurrent_writes(tmp_path):
    journal = SessionJournal()
    path = await journal.start(tmp_path / "nested", SerialConfig("COM3", 250000))
    stamp = "2026-12-01T13:06:00.123+08:00"
    payloads = [b"first\r\n", "串口\n".encode(), b"\x00\xff\n"]
    await asyncio.gather(*(journal.record("RX", payload, "utf-8", stamp) for payload in payloads))
    await journal.close()
    await journal.close()
    content = path.read_text(encoding="utf-8")
    assert path.suffix == ".txt"
    assert "Port: COM3 | Baud rate: 250000" in content
    assert content.split("\n\n", 1)[1] == (
        f"[{stamp}] RX  first\n[{stamp}] RX  串口\n[{stamp}] RX  \\x00\ufffd\n"
    )


@pytest.mark.parametrize("encoding", ["utf-8", "gb18030"])
async def test_streamed_characters_line_endings_and_immediate_flush(tmp_path, encoding):
    journal = SessionJournal()
    path = await journal.start(tmp_path, SerialConfig("COM3"))
    first = "2026-12-01T13:06:00.123+08:00"
    later = "2026-12-01T13:06:01.456+08:00"
    await journal.record("RX", b"part", encoding, first)
    assert path.read_text(encoding="utf-8").endswith(f"[{first}] RX  part")
    for byte in "ial中文\r".encode(encoding):
        await journal.record("RX", bytes([byte]), encoding, later)
    await journal.record("RX", b"\nnext\n\n", encoding, later)
    await journal.close()
    assert path.read_text(encoding="utf-8").split("\n\n", 1)[1] == (
        f"[{first}] RX  partial中文\n[{later}] RX  next\n[{later}] RX  \n"
    )


async def test_direction_changes_keep_independent_decoders(tmp_path):
    journal = SessionJournal()
    path = await journal.start(tmp_path, SerialConfig("COM3"))
    stamp = timestamp()
    await journal.record("RX", b"\xe4", "utf-8", stamp)
    await journal.record("TX", b"command", "utf-8", stamp)
    await journal.record("RX", b"\xb8\xad ready", "utf-8", stamp)
    await journal.record("TX", b"!", "utf-8", stamp)
    await journal.close()
    assert path.read_text(encoding="utf-8").split("\n\n", 1)[1] == (
        f"[{stamp}] TX  command\n[{stamp}] RX  中 ready\n[{stamp}] TX  !\n"
    )


async def test_encoding_changes_close_and_restart_flush_pending_characters(tmp_path):
    journal = SessionJournal()
    first = await journal.start(tmp_path, SerialConfig("COM3"))
    stamp = timestamp()
    await journal.record("RX", b"\xe4", "utf-8", stamp)
    await journal.record("RX", "中文\n".encode("gb18030"), "gb18030", stamp)
    await journal.record("RX", b"\xe4", "utf-8", stamp)
    await journal.close()
    assert first.read_text(encoding="utf-8").split("\n\n", 1)[1] == (
        f"[{stamp}] RX  \ufffd中文\n[{stamp}] RX  \ufffd\n"
    )
    second = await journal.start(tmp_path, SerialConfig("COM3"))
    await journal.record("RX", b"fresh", "utf-8", stamp)
    await journal.close()
    assert second != first
    assert second.read_text(encoding="utf-8").split("\n\n", 1)[1] == f"[{stamp}] RX  fresh\n"


async def test_invalid_directory_refuses_session(tmp_path):
    directory = tmp_path / "not_a_directory"
    directory.write_text("occupied")
    journal = SessionJournal()
    with pytest.raises(SerialToolError, match="Cannot create log"):
        await journal.start(directory, SerialConfig("COM3"))
    await journal.close()


async def test_disk_write_failure_is_reported(tmp_path, monkeypatch):
    journal = SessionJournal()
    await journal.start(tmp_path, SerialConfig("COM3"))

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(journal, "_append", fail)
    with pytest.raises(SerialToolError, match="disk full"):
        await journal.record("TX", b"data", "utf-8", timestamp())
    await journal.close()
