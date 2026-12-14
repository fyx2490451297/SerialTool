"""Application behavior without constructing a Qt window or opening a device."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from serialtool.controllers.connection import ConnectionController
from serialtool.controllers.transmission import TransmissionController
from serialtool.core.commands import Command
from serialtool.core.models import ConnectionState

CMD = Command("Read", "Test", "GET", "text", "lf", False)


@pytest.mark.asyncio
async def test_session_change_invalidates_queued_and_unconfirmed_writes():
    service = SimpleNamespace(state=ConnectionState.CONNECTED, send=AsyncMock())
    queue = []
    tx = TransmissionController(service, queue.append)
    job = tx.prepare(CMD, "utf-8")
    tx.submit(job)
    tx.reset_session()
    await queue.pop()
    tx.submit(job)
    assert not queue and not service.send.await_count
    tx.submit(tx.prepare(CMD, "utf-8"))
    tx.submit(tx.prepare(CMD, "utf-8"))
    await queue.pop()
    service.send.assert_awaited_once_with(b"GET\n")
    assert not queue


@pytest.mark.asyncio
async def test_stop_during_write_does_not_restart_timer():
    queue = []
    service = SimpleNamespace(state=ConnectionState.CONNECTED)
    tx = TransmissionController(service, queue.append)
    service.send = AsyncMock(side_effect=lambda _: tx.stop_repeat())
    tx.submit(tx.prepare(CMD, "ascii", 100))
    await queue.pop()
    assert tx.available and not tx.timer.isActive()
    service.send.assert_awaited_once_with(b"GET\n")


@pytest.mark.asyncio
async def test_scan_recovers_from_failure():
    service = SimpleNamespace(available_ports=AsyncMock(side_effect=[OSError("busy"), []]))
    ports = ConnectionController(service)
    with pytest.raises(OSError, match="busy"):
        await ports.scan()
    assert await ports.scan() == []
