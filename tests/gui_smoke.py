"""Run a real Qt/qasync application without a display or physical serial device."""

import asyncio
import csv
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fake_serial import FakeSerial

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import (  # noqa: E402
    QMargins,
    QPoint,
    QPointF,
    QRect,
    QSettings,
    QSize,
    Qt,
    qInstallMessageHandler,
)
from PyQt6.QtGui import QFontDatabase, QWheelEvent  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QWidget,
)
from qasync import QEventLoop  # noqa: E402

from serialtool.core.binary import Field, Protocol  # noqa: E402
from serialtool.core.commands import Command, dump_commands  # noqa: E402
from serialtool.core.models import ConnectionState  # noqa: E402
from serialtool.core.plot.analysis import Scale  # noqa: E402
from serialtool.ui.common.theme import LOG_LEVEL_COLORS  # noqa: E402
from serialtool.ui.main_window import MainWindow  # noqa: E402


async def wait_for_received(window: MainWindow, byte_count: int) -> None:
    ready = asyncio.Event()

    def check(*args):
        if window.rx.rx_bytes == byte_count:
            ready.set()

    window.service.data_received.connect(check)
    try:
        check()
        async with asyncio.timeout(5):
            await ready.wait()
            window.monitor.terminal.flush()
    finally:
        window.service.data_received.disconnect(check)


def exercise_stream_display(window: MainWindow) -> None:
    window.monitor.clear_terminal()
    stamp = "2026-11-25T08:48:22.135+08:00"
    window.rx.feed("RX", b"[", stamp)
    window.monitor.terminal.flush()
    assert window.monitor.terminal.toPlainText() == "[08:48:22.135] RX  ["
    chunks = (
        b"89011] [INFO] ADC samp",
        b"les: ADC0=6675 ADC1=667",
        b"4 pairs=22249728 DMA ex",
        b"ceptions=0\r",
        b"\n",
    )
    for chunk in chunks:
        window.rx.feed("RX", chunk, "2026-11-25T08:48:22.140+08:00")
    window.monitor.terminal.flush()
    assert window.monitor.terminal.toPlainText() == (
        "[08:48:22.135] RX  [89011] [INFO] ADC samples: "
        "ADC0=6675 ADC1=6674 pairs=22249728 DMA exceptions=0\n"
    )
    window.rx.feed("RX", b"one\r\ntwo\n\nthree", stamp)
    window.monitor.terminal.flush()
    assert window.monitor.terminal.toPlainText().endswith(
        "[08:48:22.135] RX  one\n"
        "[08:48:22.135] RX  two\n"
        "[08:48:22.135] RX  \n"
        "[08:48:22.135] RX  three"
    )

    window.monitor.clear_terminal()
    window.monitor.timestamps.setChecked(False)
    for chunk in (b"a", b"b\r", b"\nc\n"):
        window.rx.feed("RX", chunk, stamp)
    window.monitor.terminal.flush()
    assert window.monitor.terminal.toPlainText() == "RX  ab\nRX  c\n"

    window.monitor.clear_terminal()
    for byte in "串口\r\n".encode():
        window.rx.feed("RX", bytes([byte]), stamp)
    window.monitor.terminal.flush()
    assert window.monitor.terminal.toPlainText() == "RX  串口\n"

    window.monitor.clear_terminal()
    window.rx.feed("RX", b"partial\xe4", stamp)
    window._on_state_changed(ConnectionState.DISCONNECTED)
    window.monitor.terminal.flush()
    assert window.monitor.terminal.toPlainText() == "RX  partial\ufffd"
    window.monitor.clear_terminal()
    window.monitor.timestamps.setChecked(True)


async def exercise_display_batch(window: MainWindow) -> None:
    stamp = "2026-12-01T12:00:00.000+08:00"
    window.monitor.clear_terminal()
    ready = asyncio.Event()
    window.monitor.terminal.textChanged.connect(ready.set)
    try:
        window.rx.feed("RX", b"one", stamp)
        window.rx.feed("RX", b" two", stamp)
        await asyncio.wait_for(ready.wait(), 2)
        assert window.monitor.terminal.toPlainText() == "[12:00:00.000] RX  one two"
        window.rx.feed("TX", b"reply", stamp)
        window.rx.feed("RX", b"ok", stamp)
        window.monitor.terminal.flush()
        assert window.monitor.terminal.toPlainText().endswith(
            "\n[12:00:00.000] TX  reply\n[12:00:00.000] RX  ok"
        )
        window.rx.feed("RX", b"discard on clear", stamp)
        window.monitor.clear_terminal()
        window.monitor.terminal.flush()
        assert window.monitor.terminal.toPlainText() == ""
    finally:
        window.monitor.terminal.textChanged.disconnect(ready.set)


async def exercise_log_colors(window: MainWindow) -> None:
    window.monitor.clear_terminal()
    stamp = "2026-11-25T08:53:00.000+08:00"
    window.rx.feed("RX", b"[90011] [WA", stamp)
    window.rx.feed("RX", b"RN] temperature high\r\n", stamp)
    window.rx.feed("RX", b"[ERROR] command failed\n", stamp)
    window.rx.feed("RX", b"[INFO] warning word in the body\n", stamp)
    window.monitor.terminal.flush()
    await asyncio.sleep(0.01)
    block = window.monitor.terminal.document().firstBlock()
    for level in ("WARNING", "ERROR", "INFO"):
        ranges = block.layout().formats()
        assert ranges
        assert ranges[0].format.foreground().color().name() == LOG_LEVEL_COLORS[level]
        assert ranges[0].length == block.length() - 1
        block = block.next()
    window.monitor.terminal.flush()
    assert window.monitor.terminal.toPlainText().count("temperature high") == 1
    window._toggle_theme()
    window.monitor.terminal.flush()
    await asyncio.sleep(0.01)
    block = window.monitor.terminal.document().firstBlock()
    for level in ("WARNING", "ERROR", "INFO"):
        ranges = block.layout().formats()
        assert ranges
        assert ranges[0].format.foreground().color().name() == window._theme.log_level_colors[level]
        block = block.next()
    window._toggle_theme()
    await asyncio.sleep(0.01)
    window.monitor.clear_terminal()


def exercise_plot_window(window: MainWindow) -> None:
    window.monitor.plot_button.click()
    assert window.plot_window.isVisible()
    window.rx.feed("RX", b">ch1:1.", "2026-12-01T12:00:00.000+08:00")
    window.rx.feed("RX", b"25,ch2:-3.5\r\n>ch1:2.5,ch2:-1.0\n", "2026-12-01T12:00:00.100+08:00")
    assert set(window.plot_window.canvas.series) == {"ch1", "ch2"}
    assert list(window.plot_window.canvas.series["ch1"].points) == [(0.0, 1.25), (1.0, 2.5)]
    assert list(window.plot_window.canvas.series["ch2"].points) == [(0.0, -3.5), (1.0, -1.0)]
    window._toggle_theme()
    window.plot_window.grab()
    window._toggle_theme()
    window.plot_window.grab()
    window.plot_window.clear()
    assert not window.plot_window.canvas.series
    plot = window.plot_window
    stamp = "2026-12-01T12:00:00.000+08:00"
    window.rx.feed("RX", b">rpm:1000,iq:1\r\n>iq:2\n>rpm:1100,iq:3\n", stamp)
    assert list(plot.canvas.series["rpm"].points) == [(0, 1000), (2, 1100)]
    assert list(plot.canvas.series["iq"].points) == [(0, 1), (1, 2), (2, 3)]
    plot.mode.setCurrentIndex(plot.mode.findData("device"))
    window.rx.feed("RX", b">a:9998:1\n>a:9999:2\n>a:0:3\n>a:1:4\n", stamp)
    series = plot.canvas.series["a"]
    assert list(series.points) == [(9998, 1), (9999, 2), (10000, 3), (10001, 4)]
    assert list(series.segments) == [0, 0, 1, 1]
    plot.keep_history.setChecked(True)
    window._on_state_changed(ConnectionState.CONNECTED)
    window.rx.feed("RX", b">a:0:5\n", stamp)
    assert series.segments[-1] == 2 and series.points[-1] == (10002, 5)
    plot.grab()
    plot.keep_history.setChecked(False)
    window._on_state_changed(ConnectionState.CONNECTED)
    assert not plot.canvas.series
    plot.mode.setCurrentIndex(plot.mode.findData("host"))
    window.rx.feed("RX", b">a:1\n", stamp)
    window.rx.feed("RX", b">a:2\n", "2026-12-01T12:00:00.150+08:00")
    assert list(plot.canvas.series["a"].points) == [(0, 1), (150, 2)]
    plot.mode.setCurrentIndex(0)
    plot.close()
    assert not plot.isVisible()
    window.rx.feed("RX", b">" + b"x" * 65 + b":42\n", stamp)
    for i in range(80):
        window.rx.feed("RX", f">n{i}:1\n".encode(), stamp)
    window.rx.feed("RX", b">n0:55\n", stamp)
    assert len(plot.canvas.series) == len(plot._legend_buttons) == 32
    assert plot.canvas.axis.skipped == 49
    assert plot.canvas.series["n0"].last_value == 55
    plot.background.setChecked(False)
    window.rx.feed("RX", b">n0:77\n", stamp)
    assert plot.canvas.series["n0"].last_value == 55
    window.monitor.terminal.flush()
    assert ">n0:77" in window.monitor.terminal.toPlainText()
    plot.show()
    window.rx.feed("RX", b">n0:88\n", stamp)
    assert plot.canvas.series["n0"].last_value == 88
    assert plot.canvas.series["n0"].segments[-1] == 1
    plot.clear()
    plot.background.setChecked(True)
    plot.close()
    window._on_state_changed(ConnectionState.DISCONNECTED)
    window.monitor.clear_terminal()


async def exercise_measurements(window: MainWindow, directory: Path) -> None:
    plot = window.plot_window
    canvas = plot.canvas
    plot.show()
    plot.clear()
    stamp = "2026-12-14T12:00:00.000+08:00"
    window.rx.feed("RX", b">rpm:1000,iq:1\n>iq:2\n>rpm:1100,iq:3\n", stamp)
    plot.channel.setCurrentText("iq")
    plot.settings_button.click()
    dialog = plot.findChild(QDialog)
    assert dialog is not None
    dialog.findChild(QComboBox).setCurrentIndex(1)
    unit, gain, offset = dialog.findChildren(QLineEdit)
    unit.setText("A")
    gain.setText("2")
    offset.setText("-1")
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
    assert canvas.series["iq"].scale == Scale("A", 2, -1, True)
    plot.set_scale("iq", Scale("A", 2, -1, True, "#1188cc"))
    plot.set_scale("rpm", Scale("rpm"))
    plot.channel.setCurrentText("iq")
    plot.grab()
    center = canvas.plot_rect.center()
    wheel = QWheelEvent(
        center,
        center,
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    QApplication.sendEvent(canvas, wheel)
    assert plot.pause_button.isChecked() and canvas.view[0] > 0
    old = canvas.view[0]
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=center.toPoint())
    QTest.mouseMove(canvas, center.toPoint() + QPoint(30, 0))
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=center.toPoint() + QPoint(30, 0))
    assert canvas.view[0] < old
    plot.fit_button.click()
    plot.measure_button.click()
    plot.grab()
    for edge in (canvas.plot_rect.left() + 2, canvas.plot_rect.right() - 2):
        QTest.mouseClick(
            canvas,
            Qt.MouseButton.LeftButton,
            pos=QPointF(edge, canvas.plot_rect.center().y()).toPoint(),
        )
    assert canvas.cursors == [0, 2]
    assert "Δframes 2" in plot.readout.text() and "ΔY 4 A" in plot.readout.text()
    assert "Mean 3" in plot.readout.text() and "N 3" in plot.readout.text()
    assert list(canvas.series["iq"].points) == [(0, 1), (1, 2), (2, 3)]
    window.rx.feed("RX", b">iq:4\n", stamp)
    assert plot.snapshot()["iq"][1][-1].raw == 3
    path = directory / "sparse.csv"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
        plot.csv_button.click()
    plot.pause_button.click()
    assert not canvas.cursors and canvas.view is None
    assert plot.snapshot()["iq"][1][-1].raw == 4
    await window.tasks.drain()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 3 and rows[1]["raw:rpm"] == ""
    assert rows[2]["display:iq [A]"] == "5" and float(rows[2]["raw:iq"]) == 3
    plot.mode.setCurrentIndex(plot.mode.findData("device"))
    plot.unit.setCurrentText("ms")
    window.rx.feed("RX", b">a:100:1\n>a:105:4\n>a:1:5\n", stamp)
    plot.measure_button.click()
    canvas.cursors = [100, 105]
    plot._measurement()
    assert "Δt 5 ms" in plot.readout.text()
    canvas.cursors = [100, 106]
    plot._measurement()
    assert "Different segments" in plot.readout.text()
    plot.mode.setCurrentIndex(0)
    plot.close()
    window.monitor.clear_terminal()


async def exercise_commands(window: MainWindow, root: Path) -> None:
    bar = window.monitor.commands
    assert not bar.repeat.isChecked()
    port = window.service._serial
    assert window.status.duration.text().count(":") == 2
    with patch(
        "serial.tools.list_ports.comports",
        return_value=[SimpleNamespace(device="COM8", description="New", vid=4660, pid=171)],
    ):
        await window.link.refresh_ports(auto=True)
        assert window.connection.selected_port() == "COM3"
        assert "not detected" in window.connection.port_combo.currentText()
        assert "VID:1234 PID:00AB" in window.connection.port_combo.itemText(0)
        assert window.service._serial is port
    await window.link.refresh_ports(auto=True)
    assert window.connection.selected_port() == "COM3"
    assert "Test device" in window.connection.port_combo.toolTip()

    window.monitor.send_editor.setPlainText("GET ${id}")
    panel = window.command_panel
    monitor = window.monitor
    for width in (1455, 1220):
        window.resize(width, 820)
        await asyncio.sleep(0)
        terminal_top = monitor.terminal.mapTo(monitor, QPoint()).y()
        title_position = monitor.monitor_title.pos()
        bar.library.click()
        await asyncio.sleep(0)
        assert monitor.monitor_title.isVisible()
        assert monitor.monitor_title.pos() == title_position
        assert monitor.terminal.mapTo(monitor, QPoint()).y() == terminal_top
        row = (
            monitor.timestamps,
            monitor.autoscroll,
            monitor.wrap,
            monitor.pause,
            monitor.plot_button,
            monitor.clear_button,
            monitor.export_button,
        )
        for button in row:
            assert (
                abs(button.geometry().center().y() - monitor.display_mode.geometry().center().y())
                <= 1
            )
            assert monitor.contentsRect().contains(button.geometry())
            assert button.width() >= button.minimumSizeHint().width()
        if width == 1455:
            assert monitor.export_button.text() == "Export"
        else:
            assert not monitor.export_button.icon().isNull()
        bar.library.click()
    bar.library.click()
    await asyncio.sleep(0)
    assert panel.isVisible() and window.monitor.isVisible()
    sidebar = window.workspace.sidebar
    assert sidebar.isVisible() and window.monitor.sidebar_button.isChecked()
    assert sidebar.geometry().right() < window.monitor.geometry().left()
    assert panel.geometry().left() > window.monitor.geometry().right()
    assert window.monitor.contentsRect().contains(window.monitor.pause.geometry())
    window.monitor.sidebar_button.click()
    assert panel.isVisible() and not sidebar.isVisible()
    bar.library.click()
    assert not sidebar.isVisible() and not panel.isVisible()
    bar.library.click()
    assert not sidebar.isVisible() and panel.isVisible()
    window.monitor.sidebar_button.click()
    assert sidebar.isVisible() and panel.isVisible()
    window._fit_available_area(QRect(0, 0, 1024, 720), QMargins())
    window.resize(1024, 720)
    await asyncio.sleep(0)
    assert sidebar.isVisible() and panel.isVisible() and window.monitor.isVisible()
    assert panel.geometry().right() == window.workspace.rect().right()
    assert panel.geometry().left() > sidebar.geometry().right()
    bar.library.click()
    assert sidebar.isVisible() and not panel.isVisible()
    bar.library.click()
    assert sidebar.isVisible() and panel.isVisible()

    window._fit_available_area(QRect(0, 0, 1920, 1080), QMargins(8, 30, 8, 8))
    window.resize(630, 510)
    assert window.size() == QSize(1220, 720)
    assert sidebar.isVisible()
    window._fit_available_area(QRect(0, 0, 630, 510), QMargins())
    window.resize(630, 510)
    await asyncio.sleep(0)
    assert panel.isVisible() and window.monitor.isVisible()
    assert panel.geometry().left() > window.monitor.geometry().right()
    assert window.monitor.contentsRect().contains(window.monitor.pause.geometry())
    for widget in (monitor.send_button, monitor.commands, monitor.send_editor):
        assert widget.parentWidget().rect().contains(widget.geometry())
        assert monitor.rect().contains(QRect(widget.mapTo(monitor, QPoint()), widget.size()))
    assert window.monitor.terminal.height() > 40
    window._fit_available_area(QRect(0, 0, 1920, 1080), QMargins())
    window.resize(1440, 820)
    await asyncio.sleep(0)
    assert panel.isVisible() and window.monitor.isVisible() and panel.width() == panel.WIDTH

    panel.save_editor.click()
    dialog = QApplication.activeModalWidget()
    dialog.name.setText("Read")
    dialog.accept()
    assert panel.commands[0].name == "Read"
    panel.search.setText("unknown")
    assert panel.cards[0].isHidden()
    panel.search.setText("get")
    assert not panel.cards[0].isHidden()
    with patch.object(QInputDialog, "getText", return_value=("", False)):
        panel.cards[0].send.click()
    assert not port.transmitted
    cmd = Command("Ping", "Diagnostics", "A0 ${value}", "hex", "crlf", True)
    path = root / "templates.json"
    path.write_text(dump_commands([cmd]), encoding="utf8")
    buttons = QMessageBox.StandardButton
    with (
        patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")),
        patch.object(QMessageBox, "question", return_value=buttons.Yes),
    ):
        panel._import()
    assert panel.commands == [cmd]
    export = root / "export.json"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(export), "")):
        panel._export()
    assert path.read_text(encoding="utf8") == export.read_text(encoding="utf8")
    with patch.object(QInputDialog, "getText", return_value=("FE", True)):
        panel.cards[0].load.trigger()
    assert window.monitor.send_editor.toPlainText() == "A0 FE"
    assert bar.confirm.isChecked()
    with patch.object(QMessageBox, "exec", return_value=buttons.No):
        window.monitor.send_button.click()
        bar.repeat.click()
    assert not port.transmitted and not bar.history and not bar.repeat.isChecked()
    window.monitor.send_editor.setPlainText("unsent draft")
    window.monitor.clear_after_send.setChecked(True)
    with patch.object(QInputDialog, "getText", return_value=("FE", True)):
        with patch.object(QMessageBox, "exec", return_value=buttons.No):
            panel.cards[0].send.click()
        assert not port.transmitted
        with patch.object(QMessageBox, "exec", return_value=buttons.Yes):
            panel.cards[0].send.click()
            assert not panel.cards[0].send.isEnabled()
            panel.cards[0].send.click()
    await window.tasks.drain()
    assert window.monitor.send_editor.toPlainText() == "unsent draft"
    window.monitor.clear_after_send.setChecked(False)
    await window.tasks.drain()
    assert port.transmitted == b"\xa0\xfe\r\n"
    window.monitor.send_editor.clear()
    bar._populate_history()
    bar.history_menu.actions()[0].trigger()
    assert window.monitor.send_editor.toPlainText() == "A0 FE"
    assert bar.confirm.isChecked() and len(port.transmitted) == 4

    window.sender.load_command(Command("read", "G", "GET", "text", "lf", False))
    bar.interval.setValue(50)
    twice = asyncio.Event()

    def sent(direction, data, stamp):
        if len(port.transmitted) >= 12:
            window.status.stop_repeat.click()
            twice.set()

    window.service.data_received.connect(sent)
    with patch.object(QMessageBox, "exec", return_value=buttons.Yes):
        bar.repeat.click()
        assert not window.monitor.send_button.isEnabled() and not panel.cards[0].send.isEnabled()
        await asyncio.wait_for(twice.wait(), 3)
        window.service.data_received.disconnect(sent)
        assert port.transmitted == b"\xa0\xfe\r\nGET\nGET\n"
        assert not window.tx.timer.isActive()
        assert not bar.repeat.isChecked() and len(bar.history) == 2
        bar.repeat.click()
        await window.tasks.drain()
        assert window.tx.timer.isActive()
        await window.link.toggle_connection()
        assert not window.tx.timer.isActive() and not bar.repeat.isChecked()
        await window.link.toggle_connection()
        assert not window.service._serial.transmitted
        assert not bar.repeat.isChecked()
        with (
            patch.object(window.service._serial, "write", side_effect=OSError("write failed")),
            patch.object(window, "_report_error") as report,
        ):
            bar.repeat.click()
            await window.tasks.drain()
            await window.service.shutdown()
            assert report.called
        assert not bar.repeat.isChecked() and not window.tx.timer.isActive()
    await window.link.toggle_connection()
    assert not window.service._serial.transmitted

    panel.new.click()
    dialog = QApplication.activeModalWidget()
    dialog.name.setText("Test")
    dialog.body.setPlainText("CHECK")
    dialog.accept()
    assert len(panel.cards) == 2
    panel.cards[1].edit_action.trigger()
    dialog = QApplication.activeModalWidget()
    dialog.name.setText("Status")
    dialog.body.setPlainText("STATUS")
    dialog.accept()
    assert len(panel.cards) == 2 and panel.cards[1].command.name == "Status"
    assert not window.service._serial.transmitted
    panel.cards[1].send.click()
    await window.tasks.drain()
    assert window.service._serial.transmitted == b"STATUS\n"
    await window.link.toggle_connection()
    assert not panel.cards[0].send.isEnabled()
    assert panel._store([cmd])
    bar.library.click()
    await window.link.toggle_connection()
    window.sender.load_command(Command("", "", "", "text", "none", False))


def exercise_inspector(window):
    window.monitor.clear_terminal()
    stamp = "2026-12-14T10:15:30.100+08:00"
    window.rx.feed("RX", b"[INFO] Start\n[ERROR] Temp 42\n[WARN] Temp 43\n", stamp)
    window.rx.feed("TX", b"GET TEMP\n", stamp)
    window._append_system("Test")
    original = window.monitor.terminal.toPlainText()
    window.monitor.find_button.click()
    search = window.monitor.inspector
    assert search.model.rowCount() == 5 and "Errors (all): 1" in search.status.text()
    search.query.setText("temp")
    search.refresh()
    assert search.model.rowCount() == 3
    search.case.setChecked(True)
    assert search.model.rowCount() == 0
    search.case.setChecked(False)
    search.regex.setChecked(True)
    search.query.setText("[")
    search.refresh()
    assert "Invalid regex" in search.status.text()
    search.query.setText(r"Temp \d+")
    search.refresh()
    assert search.model.rowCount() == 2
    search.step(1)
    assert "42" in window.monitor.terminal.textCursor().selectedText()
    search.step(-1)
    assert "43" in window.monitor.terminal.textCursor().selectedText()
    search.mark.click()
    search.marked.setChecked(True)
    assert search.model.rowCount() == 1
    search.level.setCurrentText("ERROR")
    assert search.model.rowCount() == 0
    search.clear_filters()
    search.direction.setCurrentText("TX")
    assert search.model.rowCount() == 1
    search.clear_filters()
    search.marked.setChecked(True)
    assert search.model.rowCount() == 1
    search.mark.click()
    assert search.model.rowCount() == 0
    assert window.monitor.terminal.toPlainText() == original
    search.close()
    search.clear_filters()
    window.monitor.clear_terminal()


async def exercise_profiles(window, root):
    profiles = window.profiles
    assert profiles.current == ""
    window.connection.baud_combo.setCurrentText("921600")
    window.monitor.encoding_combo.setCurrentText("gb18030")
    window.recording.directory = root / "motor"
    window.connection.port_combo.setCurrentIndex(window.connection.port_combo.findData("COM3"))
    cmd = Command("Status", "Motor", "STATUS", "text", "crlf", True)
    assert window.command_panel._store([cmd])
    plot = window.plot_window
    plot.window_combo.setCurrentIndex(3)
    window.rx.feed("RX", b">Iq:4\n", "2026-12-14T01:00:00.000+08:00")
    plot.set_scale("Iq", Scale("A", 0.01, 0, True, "#008888"))
    window.connection.recording_checkbox.setChecked(True)
    window.connection.raw_checkbox.setChecked(True)
    window.monitor.send_editor.setPlainText("not sent")
    with patch.object(QInputDialog, "getText", return_value=("Power", True)):
        profiles.create()
    await window.tasks.drain()
    assert profiles.current and profiles.combo.currentText() == "Power"
    assert window.service._serial is None and not window.command_panel.commands
    assert (
        not window.connection.recording_checkbox.isChecked()
        and not window.connection.raw_checkbox.isChecked()
    )
    assert (
        not window.monitor.commands.repeat.isChecked()
        and not window.monitor.send_editor.toPlainText()
    )
    assert not plot.canvas.series and plot.window_combo.currentData() == 500
    assert window.connection.baud_combo.currentText() == "115200"
    assert window.monitor.encoding_combo.currentText() == "utf-8"
    window.connection.baud_combo.setCurrentText("460800")
    window.recording.directory = root / "power"
    profiles.requested.emit("")
    await window.tasks.drain()
    assert window.connection.baud_combo.currentText() == "921600"
    assert window.monitor.encoding_combo.currentText() == "gb18030"
    assert window.recording.directory == root / "motor"
    assert window.command_panel.commands == [cmd]
    assert window.connection.selected_port() == "COM3"
    assert plot.window_combo.currentData() == 1000
    window.rx.feed("RX", b">Iq:5\n", "2026-12-14T01:00:00.000+08:00")
    assert plot.canvas.series["Iq"].scale == Scale("A", 0.01, 0, True, "#008888")
    assert not window.service.capturing and not window.service.recording
    assert not (root / "motor").exists()
    window.monitor.encoding_combo.setCurrentText("utf-8")
    window.command_panel._store([])
    window.monitor.clear_terminal()
    plot.clear()


async def exercise_protocol(window: MainWindow, root: Path):
    window.monitor.protocol_button.click()
    dialog = window.protocol
    assert dialog.isVisible() and not window.rx.protocol.active
    dialog.preview()
    assert "Valid 1" in dialog.result.toPlainText() and "-1.25 A" in dialog.result.toPlainText()
    assert window.rx.protocol.parser.stats.valid == 0 and not window.plot_window.canvas.series
    dialog.enable.setChecked(True)
    dialog.header.setText("!!")
    dialog.apply_button.click()
    assert not window.rx.protocol.active and "Not applied" in dialog.notice.text()
    dialog._example()
    dialog.timeout.setText("80")
    path = root / "demo.json"
    with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
        dialog._export()
    dialog.revert()
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
        dialog._import()
    assert not window.rx.protocol.active and dialog.draft().idle_ms == 80
    dialog.enable.setChecked(True)
    dialog.apply_button.click()
    assert window.rx.protocol.active and window.monitor.protocol_button.isChecked()
    window.profiles.combo.activated.emit(window.profiles.combo.findText("Power"))
    assert not window.rx.protocol.active
    window.profiles.combo.activated.emit(0)
    await window.tasks.drain()
    assert window.rx.protocol.active and window.rx.protocol.parser.protocol.idle_ms == 80
    window.recording.directory = root / "binary"
    window.connection.raw_checkbox.setChecked(True)
    await window.link.toggle_connection()
    serial = window.service._serial
    plot = window.plot_window
    plot.show()
    plot.background.setChecked(True)
    good = bytes.fromhex("AA 55 07 01 D2 04 83 FF 6A 09 05 8D 0D 0A")
    bad = good[:5] + b"\x05" + good[6:]
    raw = b">fake:88\n" + bad + good
    window.monitor.pause.setChecked(True)
    serial.feed(raw[:-4])
    await wait_for_received(window, len(raw) - 4)
    assert window.rx.protocol.parser.stats.crc == 1 and window.rx.protocol.parser.stats.valid == 0
    assert not plot.canvas.series
    serial.feed(raw[-4:])
    await wait_for_received(window, len(raw))
    assert set(plot.canvas.series) == {"rpm", "Vbus", "Iq"}
    scale, iq = plot.snapshot()["Iq"]
    assert iq[0].raw == -125 and scale.apply(iq[0].raw) == -1.25 and scale.unit == "A"
    assert window.rx.protocol.parser.latest["rpm"] == 1234
    assert not serial.transmitted
    dialog.tabs.setCurrentIndex(2)
    dialog._update_live()
    assert "24.1 V" in dialog.values.toPlainText()
    dialog.grab()
    # Plausible but incomplete length. Recover only at the idle boundary.
    ready = asyncio.Event()
    window.rx.protocol.recovered.connect(lambda points: ready.set())
    partial = b"\xaa\x55\x40" + good
    serial.feed(partial)
    await asyncio.wait_for(ready.wait(), 3)
    assert window.rx.protocol.parser.stats.truncated == 1 and len(plot.snapshot()["Iq"][1]) == 2
    await window.link.toggle_connection()
    window.connection.raw_checkbox.setChecked(False)
    db = sqlite3.connect(window.service.capture_path)
    try:
        assert (
            b"".join(r[0] for r in db.execute("SELECT payload FROM chunks ORDER BY id"))
            == raw + partial
        )
    finally:
        db.close()
    # A time field drives the shared device axis; value-only fields stay off the graph.
    dialog.populate(
        Protocol(
            fields=(
                Field("time", 1, "u16", 0.5, "ms", "time"),
                Field("Iq", 3, "i16", 0.01, "A"),
                Field("Vbus", 5, "u16", 0.01, "V", "value"),
            )
        )
    )
    dialog.apply_button.click()
    stamp = "2026-12-14T01:00:00.000+08:00"
    window.rx.feed("RX", good, stamp)
    assert plot.unit.currentText() == "ms" and plot.canvas.axis.active == "device"
    assert set(plot.canvas.series) == {"Iq"} and plot.snapshot()["Iq"][1][0].x == 617
    dialog._example()
    dialog.apply_button.click()
    dialog.enable.setChecked(False)
    dialog.apply_button.click()
    assert not window.rx.protocol.active
    window.rx.feed("RX", b">text:1\n", stamp)
    assert set(plot.canvas.series) == {"text"}
    window.monitor.pause.setChecked(False)
    plot.clear()
    plot.close()
    dialog.close()
    window.monitor.clear_terminal()


async def exercise(window: MainWindow, directory: Path) -> None:
    assert window.size() == QSize(1220, 820)
    window.show()
    await asyncio.sleep(0.1)
    await window.tasks.drain()
    assert not window.connection.port_combo.isEditable()
    assert window.connection.baud_combo.isEditable()
    original_size = window.size()
    window.resize(original_size.width() + 100, original_size.height() + 100)
    assert window.size() != original_size
    assert window.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    assert window.statusBar().isSizeGripEnabled()
    window._fit_available_area(QRect(0, 0, 1920, 1080), QMargins(8, 30, 8, 8))
    window.resize(800, 560)
    assert window.size() == QSize(1220, 720)
    window._fit_available_area(QRect(0, 0, 816, 598), QMargins(8, 30, 8, 8))
    assert window.minimumSize() == QSize(800, 560)
    await asyncio.sleep(0)
    assert not window.workspace.sidebar.isVisible() and window.monitor.isVisible()
    window.monitor.sidebar_button.click()
    assert window.workspace.sidebar.isVisible() and not window.monitor.isVisible()
    window.connection.back_button.click()
    assert window.monitor.isVisible()
    window.resize(1220, 820)
    await asyncio.sleep(0)
    assert window.workspace.sidebar.isVisible()
    window.monitor.sidebar_button.click()
    assert not window.workspace.sidebar.isVisible()
    window.monitor.sidebar_button.click()
    await asyncio.sleep(0)
    sidebar = window.connection.connect_button.parentWidget()
    monitor = window.monitor
    assert window.workspace.sidebar.geometry().right() < monitor.geometry().left()
    sidebar_width = sidebar.width()
    for widget in (
        window.connection.port_combo,
        window.connection.flow_control,
        window.connection.connect_button,
        window.connection.recording_checkbox,
        window.connection.choose_directory_button,
    ):
        assert sidebar.contentsRect().contains(widget.geometry())
    assert monitor.terminal.height() > monitor.send_editor.height()
    assert monitor.commands.interval.size() == monitor.commands.repeat.size()
    assert 0 < monitor.send_button.x() - monitor.clear_after_send.geometry().right() <= 12
    handle = monitor.splitter.handle(1)
    start = handle.rect().center()
    before = monitor.send_editor.height()
    QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(handle, start - QPoint(0, 40))
    QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=start)
    assert monitor.send_editor.height() > before
    assert monitor.terminal.height() > monitor.send_editor.height()
    directory_text = window.connection.directory_label.toolTip()
    long_directory = "C:\\" + "long-folder-name\\" * 30 + "logs"
    window.connection.directory_label.setText(long_directory)
    await asyncio.sleep(0)
    assert window.connection.directory_label.toolTip() == long_directory
    assert window.connection.directory_label.text() != long_directory
    assert window.connection.directory_label.text().endswith("logs")
    assert (
        window.connection.directory_label.fontMetrics().horizontalAdvance(
            window.connection.directory_label.text()
        )
        <= window.connection.directory_label.contentsRect().width()
    )
    assert sidebar.width() == sidebar_width
    assert sidebar.contentsRect().contains(window.connection.choose_directory_button.geometry())
    window.connection.directory_label.setText(directory_text)
    window.grab()
    window.connection.port_combo.showPopup()
    window.connection.port_combo.hidePopup()
    await exercise_profiles(window, directory.parent)
    await exercise_protocol(window, directory.parent)
    exercise_inspector(window)
    exercise_stream_display(window)
    await exercise_display_batch(window)
    await exercise_log_colors(window)
    exercise_plot_window(window)
    await exercise_measurements(window, directory.parent)
    window.recording.directory = directory
    assert window.connection.port_combo.count() == 1
    window.connection.port_combo.setCurrentIndex(window.connection.port_combo.findData("COM3"))
    await window.link.refresh_ports()
    assert window.connection.selected_port() == "COM3"
    window.connection.baud_combo.setCurrentText("250000")
    window.monitor.line_ending.setCurrentIndex(window.monitor.line_ending.findData("none"))
    window.monitor.encoding_combo.setCurrentText("utf-8")
    await window.link.toggle_connection()
    assert window.monitor.send_button.isEnabled()
    await exercise_commands(window, directory.parent)
    window.monitor.send_editor.setPlainText("串口收发测试")
    window.monitor.send_button.click()
    await window.tasks.drain()
    window.service._serial.feed("串口接收测试".encode())
    payload_size = len("串口收发测试".encode())
    await wait_for_received(window, payload_size)
    assert "串口收发测试" in window.monitor.terminal.toPlainText()
    assert "串口接收测试" in window.monitor.terminal.toPlainText()
    assert window.rx.tx_bytes == payload_size
    assert not window.service.recording
    assert not window.connection.recording_checkbox.isChecked()
    assert window.logs.log_path is None
    assert not await asyncio.to_thread(directory.exists)
    assert not window.profiles.isEnabled()
    window.connection.raw_checkbox.setChecked(True)
    await window.tasks.drain()
    assert window.service.capturing and not window.service.recording
    capture = window.service.capture_path
    window.connection.recording_checkbox.setChecked(True)
    await window.tasks.drain()
    assert window.service.recording
    first_log = window.logs.log_path
    assert first_log is not None
    plot = window.plot_window
    payload = b"\n>current:1\n"
    window.service._serial.feed(payload)
    payload_size += len(payload)
    await wait_for_received(window, payload_size)
    plot.pause_button.click()
    payload = b">current:2\n"
    window.service._serial.feed(payload)
    payload_size += len(payload)
    await wait_for_received(window, payload_size)
    assert plot.canvas.series["current"].last_value == 1
    assert ">current:2" in first_log.read_text(encoding="utf8")
    plot.pause_button.click()
    assert plot.canvas.series["current"].last_value == 2

    window.monitor.send_mode.setCurrentIndex(window.monitor.send_mode.findData("hex"))
    window.monitor.display_mode.setCurrentIndex(window.monitor.display_mode.findData("hex"))
    window.monitor.send_editor.setPlainText("00 A0 FF")
    window.monitor.send_button.click()
    await window.tasks.drain()
    window.service._serial.feed(b"\x00\xa0\xff")
    await wait_for_received(window, payload_size + 3)
    assert "00 A0 FF" in window.monitor.terminal.toPlainText()
    window.connection.recording_checkbox.setChecked(False)
    await window.tasks.drain()
    assert not window.service.recording
    window.monitor.send_editor.setPlainText("55")
    window.monitor.send_button.click()
    await window.tasks.drain()
    window.service._serial.feed(b"\x55")
    await wait_for_received(window, payload_size + 4)
    window.connection.recording_checkbox.setChecked(True)
    await window.tasks.drain()
    assert window.service.recording
    assert window.logs.log_path != first_log
    window.monitor.pause.setChecked(True)
    before = window.monitor.terminal.toPlainText()
    window.monitor.send_editor.setPlainText("12 34")
    window.monitor.send_button.click()
    await window.tasks.drain()
    window.service._serial.feed(b"\x12\x34")
    await wait_for_received(window, payload_size + 6)
    window.monitor.terminal.flush()
    assert window.monitor.terminal.toPlainText() == before
    window.connection.raw_checkbox.setChecked(False)
    await window.tasks.drain()
    assert not window.service.capturing and window.service.recording
    db = sqlite3.connect(capture)
    try:
        chunks = list(db.execute("SELECT direction,payload FROM chunks ORDER BY id"))
        assert ("TX", b"\x12\x34") in chunks
        assert b"".join(b for d, b in chunks if d == "RX").endswith(b"\x00\xa0\xff\x55\x12\x34")
    finally:
        db.close()
    window.monitor.clear_terminal()
    window.monitor.send_editor.setPlainText("AB CD")
    window.monitor.send_button.click()
    window.close()
    await window.finished.wait()
    assert window.logs.log_path is not None
    for path, expected in (
        (first_log, "\\x00\ufffd\ufffd"),
        (window.logs.log_path, "\\x124\ufffd\ufffd"),
    ):
        assert path.suffix == ".txt"
        content = await asyncio.to_thread(path.read_text, encoding="utf-8")
        assert (
            "".join(line.split("] TX  ", 1)[1] for line in content.splitlines() if "] TX  " in line)
            == expected
        )
    assert not window.tasks.pending
    assert window.service._serial is None
    # Simulate a small frame persisted by an older release.
    legacy = QWidget()
    legacy.resize(630, 510)
    window._settings.setValue("geometry", legacy.saveGeometry())
    restored = MainWindow(window._settings)
    assert restored.width() >= 1220 and restored.height() >= 720
    restored.show()
    await asyncio.sleep(0)
    if restored.screen().availableGeometry().width() >= restored.minimumWidth():
        assert restored.screen().availableGeometry().contains(restored.frameGeometry())
    assert restored.command_panel.commands[0].name == "Ping"
    assert (
        not restored.monitor.commands.history and not restored.monitor.commands.repeat.isChecked()
    )
    assert restored.service._serial is None
    restored.profiles.combo.activated.emit(restored.profiles.combo.findText("Power"))
    assert restored.connection.baud_combo.currentText() == "460800"
    assert not restored.command_panel.commands
    restored.connection.raw_checkbox.setChecked(True)
    restored.connection.recording_checkbox.setChecked(True)
    restored.close()
    await restored.finished.wait()
    reopened = MainWindow(window._settings)
    assert reopened.profiles.combo.currentText() == "Power"
    assert reopened.connection.baud_combo.currentText() == "460800"
    assert (
        not reopened.connection.raw_checkbox.isChecked()
        and not reopened.connection.recording_checkbox.isChecked()
    )
    assert not reopened.monitor.commands.repeat.isChecked() and not reopened.service.capturing
    with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
        reopened.profiles.remove_project()
    assert reopened.profiles.combo.count() == 1 and reopened.profiles.current == ""
    assert reopened.command_panel.commands[0].name == "Ping"
    reopened.show()
    reopened.close()
    await reopened.finished.wait()


async def run_smoke(window: MainWindow, directory: Path) -> None:
    try:
        await exercise(window, directory)
    finally:
        await window.service.shutdown()


def main() -> None:
    app = QApplication([])
    for filename in ("segoeui.ttf", "segoeuib.ttf", "consola.ttf"):
        font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / filename
        if font.is_file():
            QFontDatabase.addApplicationFont(str(font))
    app.setQuitOnLastWindowClosed(False)
    svg_errors = []

    def handle_message(message_type, context, message):
        if context.category.startswith("qt.svg") and "Cannot" in message:
            svg_errors.append(message)
        print(message, file=sys.stderr)

    previous_handler = qInstallMessageHandler(handle_message)
    try:
        with tempfile.TemporaryDirectory(prefix="serialtool_smoke_") as temporary:
            directory = Path(temporary)
            settings = QSettings(str(directory / "settings.ini"), QSettings.Format.IniFormat)
            settings.setValue("port", "loop://")
            loop = QEventLoop(app)
            asyncio.set_event_loop(loop)
            window = MainWindow(settings)
            assert window.connection.port_combo.count() == 0
            with (
                loop,
                patch("serial.Serial", FakeSerial),
                patch(
                    "serial.tools.list_ports.comports",
                    return_value=[SimpleNamespace(device="COM3", description="Test device")],
                ),
            ):
                loop.run_until_complete(run_smoke(window, directory / "logs"))
        assert not svg_errors, "\n".join(svg_errors)
    finally:
        qInstallMessageHandler(previous_handler)
    print("GUI smoke passed: protocol, profiles, search, capture, plot, commands, serial I/O.")


if __name__ == "__main__":
    main()
