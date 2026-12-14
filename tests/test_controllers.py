"""Application behavior without constructing a Qt window or opening a device."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PyQt6.QtCore import QSettings

from serialtool.controllers.connection import ConnectionController
from serialtool.controllers.project import ProjectController
from serialtool.controllers.reception import ReceptionController
from serialtool.controllers.recording import RecordingController
from serialtool.controllers.transmission import TransmissionController
from serialtool.core.binary import Protocol
from serialtool.core.commands import Command
from serialtool.core.models import ConnectionState, SerialToolError
from serialtool.core.plot.buffer import PlotBuffer
from serialtool.services.command_repository import CommandRepository
from serialtool.services.settings_service import ProjectSettings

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


STAMP = "2026-12-14T01:00:00.000+08:00"


def test_live_buffer_advances_while_display_is_frozen_without_a_window():
    rx = ReceptionController(lambda: True)
    buffer = PlotBuffer()
    rx.points.connect(buffer.append_points)
    rx.feed("RX", b">rpm:1\n", STAMP)
    buffer.set_paused(True)
    rx.feed("TX", b">rpm:10\n", STAMP)
    rx.feed("RX", b">rpm:2\n", STAMP)
    assert buffer.series["rpm"].last_value == 1
    buffer.set_paused(False)
    assert [s.raw for s in buffer.series["rpm"].samples] == [1, 2]


def test_binary_stats_continue_when_plot_is_disabled():
    capturing = False
    rx = ReceptionController(lambda: capturing)
    rx.protocol.configure(Protocol(), True)
    frame = bytes.fromhex("AA 55 07 01 D2 04 83 FF 6A 09 05 8D 0D 0A")
    output = []
    rx.boundary.connect(output.append)
    rx.points.connect(lambda points, stamp: output.append(points))
    rx.feed("RX", frame, STAMP)
    assert not output and rx.protocol.parser.stats.valid == 1
    capturing = True
    rx.feed("RX", frame, STAMP)
    assert output[0] == "capture resumed"
    assert output[1][0].value == 1234


def test_project_switch_preserves_legacy_commands_on_failed_save(tmp_path):
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings = ProjectSettings(store)
    commands = CommandRepository(settings)
    commands.save([CMD])
    key = settings.create("Bench")
    projects = ProjectController(settings, SimpleNamespace(state=ConnectionState.DISCONNECTED))

    def fail():
        raise SerialToolError("full")

    with pytest.raises(SerialToolError, match="full"):
        projects.switch(key, fail)
    assert settings.current == "" and commands.load() == [CMD]
    assert projects.switch(key, settings.check_saved)
    assert commands.load() == []
    commands.save([])
    assert store.contains("commands") and store.contains(f"projects/{key}/commands")
    assert projects.switch("", settings.check_saved)
    assert commands.load() == [CMD]


@pytest.mark.asyncio
async def test_recording_failure_restores_actual_state_and_allows_retry(tmp_path):
    queue, states = [], []
    service = SimpleNamespace(
        state=ConnectionState.CONNECTED,
        recording=False,
        set_recording=AsyncMock(side_effect=OSError("full")),
    )
    recording = RecordingController(service, queue.append, tmp_path)
    recording.settled.connect(lambda raw, on: states.append((raw, on)))
    recording.request(False, True)
    assert not recording.ready
    with pytest.raises(OSError, match="full"):
        await queue.pop()
    assert recording.ready and states == [(False, False)]
