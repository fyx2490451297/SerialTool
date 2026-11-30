import asyncio
import json

import pytest

from serialtool.core.models import SerialConfig, SerialToolError
from serialtool.services.journal import SessionJournal, timestamp


async def test_lossless_records_and_concurrent_writes(tmp_path):
    journal = SessionJournal()
    path = await journal.start(tmp_path / "nested", SerialConfig("COM3", 250000))
    payloads = [b"\x00\xff\r\n", "串口".encode(), b"\xe4", b"\xb8\xad"]
    await asyncio.gather(
        *(journal.record("RX", payload, "utf-8", timestamp()) for payload in payloads)
    )
    await journal.close()
    await journal.close()
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert records[0]["config"]["baudrate"] == 250000
    assert [bytes.fromhex(record["hex"]) for record in records[1:]] == payloads
    assert [record["size"] for record in records[1:]] == list(map(len, payloads))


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

    def fail(record):
        raise OSError("disk full")

    monkeypatch.setattr(journal, "_append", fail)
    with pytest.raises(SerialToolError, match="disk full"):
        await journal.record("TX", b"data", "utf-8", timestamp())
    await journal.close()
