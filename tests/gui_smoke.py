"""Run a real Qt/qasync application without a display or physical serial device."""

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fake_serial import FakeSerial

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings, Qt, qInstallMessageHandler  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402
from qasync import QEventLoop  # noqa: E402

from serialtool.core.models import ConnectionState  # noqa: E402
from serialtool.ui.main_window import MainWindow  # noqa: E402
from serialtool.ui.theme import LOG_LEVEL_COLORS  # noqa: E402


async def wait_for_received(window: MainWindow, byte_count: int) -> None:
    ready = asyncio.Event()

    def check(*args):
        if window._rx_bytes == byte_count:
            ready.set()

    window.service.data_received.connect(check)
    try:
        check()
        async with asyncio.timeout(5):
            await ready.wait()
            window._flush_display()
    finally:
        window.service.data_received.disconnect(check)


def exercise_stream_display(window: MainWindow) -> None:
    window._clear_terminal()
    stamp = "2026-11-25T08:48:22.135+08:00"
    window._on_data("RX", b"[", stamp)
    window._flush_display()
    assert window.terminal.toPlainText() == "[08:48:22.135] RX  ["
    chunks = (
        b"89011] [INFO] ADC samp",
        b"les: ADC0=6675 ADC1=667",
        b"4 pairs=22249728 DMA ex",
        b"ceptions=0\r",
        b"\n",
    )
    for chunk in chunks:
        window._on_data("RX", chunk, "2026-11-25T08:48:22.140+08:00")
    window._flush_display()
    assert window.terminal.toPlainText() == (
        "[08:48:22.135] RX  [89011] [INFO] ADC samples: "
        "ADC0=6675 ADC1=6674 pairs=22249728 DMA exceptions=0\n"
    )
    window._on_data("RX", b"one\r\ntwo\n\nthree", stamp)
    window._flush_display()
    assert window.terminal.toPlainText().endswith(
        "[08:48:22.135] RX  one\n"
        "[08:48:22.135] RX  two\n"
        "[08:48:22.135] RX  \n"
        "[08:48:22.135] RX  three"
    )

    window._clear_terminal()
    window.timestamps.setChecked(False)
    for chunk in (b"a", b"b\r", b"\nc\n"):
        window._on_data("RX", chunk, stamp)
    window._flush_display()
    assert window.terminal.toPlainText() == "RX  ab\nRX  c\n"

    window._clear_terminal()
    for byte in "串口\r\n".encode():
        window._on_data("RX", bytes([byte]), stamp)
    window._flush_display()
    assert window.terminal.toPlainText() == "RX  串口\n"

    window._clear_terminal()
    window._on_data("RX", b"partial\xe4", stamp)
    window._on_state_changed(ConnectionState.DISCONNECTED)
    window._flush_display()
    assert window.terminal.toPlainText() == "RX  partial\ufffd"
    window._clear_terminal()
    window.timestamps.setChecked(True)


async def exercise_display_batch(window: MainWindow) -> None:
    stamp = "2026-12-01T12:00:00.000+08:00"
    window._clear_terminal()
    ready = asyncio.Event()
    window.terminal.textChanged.connect(ready.set)
    try:
        window._on_data("RX", b"one", stamp)
        window._on_data("RX", b" two", stamp)
        await asyncio.wait_for(ready.wait(), 2)
        assert window.terminal.toPlainText() == "[12:00:00.000] RX  one two"
        window._on_data("TX", b"reply", stamp)
        window._on_data("RX", b"ok", stamp)
        window._flush_display()
        assert window.terminal.toPlainText().endswith(
            "\n[12:00:00.000] TX  reply\n[12:00:00.000] RX  ok"
        )
        window._on_data("RX", b"discard on clear", stamp)
        window._clear_terminal()
        window._flush_display()
        assert window.terminal.toPlainText() == ""
    finally:
        window.terminal.textChanged.disconnect(ready.set)


async def exercise_log_colors(window: MainWindow) -> None:
    window._clear_terminal()
    stamp = "2026-11-25T08:53:00.000+08:00"
    window._on_data("RX", b"[90011] [WA", stamp)
    window._on_data("RX", b"RN] temperature high\r\n", stamp)
    window._on_data("RX", b"[ERROR] command failed\n", stamp)
    window._on_data("RX", b"[INFO] warning word in the body\n", stamp)
    window._flush_display()
    await asyncio.sleep(0.01)
    block = window.terminal.document().firstBlock()
    for level in ("WARNING", "ERROR", "INFO"):
        ranges = block.layout().formats()
        assert ranges
        assert ranges[0].format.foreground().color().name() == LOG_LEVEL_COLORS[level]
        assert ranges[0].length == block.length() - 1
        block = block.next()
    window._flush_display()
    assert window.terminal.toPlainText().count("temperature high") == 1
    window._toggle_theme()
    window._flush_display()
    await asyncio.sleep(0.01)
    block = window.terminal.document().firstBlock()
    for level in ("WARNING", "ERROR", "INFO"):
        ranges = block.layout().formats()
        assert ranges
        assert ranges[0].format.foreground().color().name() == window._theme.log_level_colors[level]
        block = block.next()
    window._toggle_theme()
    await asyncio.sleep(0.01)
    window._clear_terminal()


def exercise_plot_window(window: MainWindow) -> None:
    window.plot_button.click()
    assert window.plot_window.isVisible()
    window._on_data("RX", b">ch1:1.", "2026-12-01T12:00:00.000+08:00")
    window._on_data("RX", b"25,ch2:-3.5\r\n>ch1:2.5,ch2:-1.0\n", "2026-12-01T12:00:00.100+08:00")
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
    window._on_data("RX", b">rpm:1000,iq:1\r\n>iq:2\n>rpm:1100,iq:3\n", stamp)
    assert list(plot.canvas.series["rpm"].points) == [(0, 1000), (2, 1100)]
    assert list(plot.canvas.series["iq"].points) == [(0, 1), (1, 2), (2, 3)]
    plot.mode.setCurrentIndex(plot.mode.findData("device"))
    window._on_data("RX", b">a:9998:1\n>a:9999:2\n>a:0:3\n>a:1:4\n", stamp)
    series = plot.canvas.series["a"]
    assert list(series.points) == [(9998, 1), (9999, 2), (10000, 3), (10001, 4)]
    assert list(series.segments) == [0, 0, 1, 1]
    plot.keep_history.setChecked(True)
    window._on_state_changed(ConnectionState.CONNECTED)
    window._on_data("RX", b">a:0:5\n", stamp)
    assert series.segments[-1] == 2 and series.points[-1] == (10002, 5)
    plot.grab()
    plot.keep_history.setChecked(False)
    window._on_state_changed(ConnectionState.CONNECTED)
    assert not plot.canvas.series
    plot.mode.setCurrentIndex(plot.mode.findData("host"))
    window._on_data("RX", b">a:1\n", stamp)
    window._on_data("RX", b">a:2\n", "2026-12-01T12:00:00.150+08:00")
    assert list(plot.canvas.series["a"].points) == [(0, 1), (150, 2)]
    plot.mode.setCurrentIndex(0)
    plot.close()
    assert not plot.isVisible()
    window._on_data("RX", b">" + b"x" * 65 + b":42\n", stamp)
    for i in range(80):
        window._on_data("RX", f">n{i}:1\n".encode(), stamp)
    window._on_data("RX", b">n0:55\n", stamp)
    assert len(plot.canvas.series) == len(plot._legend_buttons) == 32
    assert plot.canvas.axis.skipped == 49
    assert plot.canvas.series["n0"].last_value == 55
    plot.background.setChecked(False)
    window._on_data("RX", b">n0:77\n", stamp)
    assert plot.canvas.series["n0"].last_value == 55
    window._flush_display()
    assert ">n0:77" in window.terminal.toPlainText()
    plot.show()
    window._on_data("RX", b">n0:88\n", stamp)
    assert plot.canvas.series["n0"].last_value == 88
    assert plot.canvas.series["n0"].segments[-1] == 1
    plot.clear()
    plot.background.setChecked(True)
    plot.close()
    window._on_state_changed(ConnectionState.DISCONNECTED)
    window._clear_terminal()


async def exercise(window: MainWindow, directory: Path) -> None:
    window.show()
    await asyncio.sleep(0.1)
    await asyncio.gather(*tuple(window._tasks))
    assert not window.port_combo.isEditable()
    assert window.baud_combo.isEditable()
    original_size = window.size()
    window.resize(original_size.width() + 100, original_size.height() + 100)
    assert window.size() == original_size
    assert not window.windowFlags() & Qt.WindowType.WindowMaximizeButtonHint
    assert not window.statusBar().isSizeGripEnabled()
    sidebar = window.connect_button.parentWidget()
    monitor = window.terminal.parentWidget()
    assert sidebar.geometry().right() < monitor.geometry().left()
    sidebar_width = sidebar.width()
    for widget in (
        window.port_combo,
        window.flow_control,
        window.connect_button,
        window.recording_checkbox,
        window.choose_directory_button,
    ):
        assert sidebar.contentsRect().contains(widget.geometry())
    assert window.terminal.height() > window.send_editor.height()
    directory_text = window.directory_label.toolTip()
    long_directory = "C:\\" + "long-folder-name\\" * 30 + "logs"
    window.directory_label.setText(long_directory)
    await asyncio.sleep(0)
    assert window.directory_label.toolTip() == long_directory
    assert window.directory_label.text() != long_directory
    assert window.directory_label.text().endswith("logs")
    assert (
        window.directory_label.fontMetrics().horizontalAdvance(window.directory_label.text())
        <= window.directory_label.contentsRect().width()
    )
    assert sidebar.width() == sidebar_width
    assert sidebar.contentsRect().contains(window.choose_directory_button.geometry())
    window.directory_label.setText(directory_text)
    window.grab()
    window.port_combo.showPopup()
    window.port_combo.hidePopup()
    exercise_stream_display(window)
    await exercise_display_batch(window)
    await exercise_log_colors(window)
    exercise_plot_window(window)
    window.log_directory = directory
    assert window.port_combo.count() == 1
    window.port_combo.setCurrentIndex(window.port_combo.findData("COM3"))
    await window._refresh_ports()
    assert window._selected_port() == "COM3"
    window.baud_combo.setCurrentText("250000")
    window.line_ending.setCurrentIndex(window.line_ending.findData("none"))
    window.encoding_combo.setCurrentText("utf-8")
    await window._toggle_connection()
    assert window.send_button.isEnabled()
    window.send_editor.setPlainText("串口收发测试")
    await window._send()
    window.service._serial.feed("串口接收测试".encode())
    payload_size = len("串口收发测试".encode())
    await wait_for_received(window, payload_size)
    assert "串口收发测试" in window.terminal.toPlainText()
    assert "串口接收测试" in window.terminal.toPlainText()
    assert window._tx_bytes == payload_size
    assert not window.service.recording
    assert not window.recording_checkbox.isChecked()
    assert window._log_path is None
    assert not await asyncio.to_thread(directory.exists)
    window.recording_checkbox.setChecked(True)
    await asyncio.gather(*tuple(window._tasks))
    assert window.service.recording
    first_log = window._log_path
    assert first_log is not None

    window.send_mode.setCurrentIndex(window.send_mode.findData("hex"))
    window.display_mode.setCurrentIndex(window.display_mode.findData("hex"))
    window.send_editor.setPlainText("00 A0 FF")
    await window._send()
    window.service._serial.feed(b"\x00\xa0\xff")
    await wait_for_received(window, payload_size + 3)
    assert "00 A0 FF" in window.terminal.toPlainText()
    window.recording_checkbox.setChecked(False)
    await asyncio.gather(*tuple(window._tasks))
    assert not window.service.recording
    window.send_editor.setPlainText("55")
    await window._send()
    window.service._serial.feed(b"\x55")
    await wait_for_received(window, payload_size + 4)
    window.recording_checkbox.setChecked(True)
    await asyncio.gather(*tuple(window._tasks))
    assert window.service.recording
    assert window._log_path != first_log
    window.pause.setChecked(True)
    before = window.terminal.toPlainText()
    window.send_editor.setPlainText("12 34")
    await window._send()
    window.service._serial.feed(b"\x12\x34")
    await wait_for_received(window, payload_size + 6)
    window._flush_display()
    assert window.terminal.toPlainText() == before
    window._clear_terminal()
    window.send_editor.setPlainText("AB CD")
    window._spawn(window._send())
    window.close()
    await window.finished.wait()
    assert window._log_path is not None
    for path, expected in (
        (first_log, "\\x00\ufffd\ufffd"),
        (window._log_path, "\\x124\ufffd\ufffd"),
    ):
        assert path.suffix == ".txt"
        content = await asyncio.to_thread(path.read_text, encoding="utf-8")
        assert (
            "".join(line.split("] TX  ", 1)[1] for line in content.splitlines() if "] TX  " in line)
            == expected
        )
    assert not window._tasks
    assert window.service._serial is None


async def run_smoke(window: MainWindow, directory: Path) -> None:
    try:
        await exercise(window, directory)
    finally:
        await window.service.shutdown()


def main() -> None:
    app = QApplication([])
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
            assert window.port_combo.count() == 0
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
    print("GUI smoke passed: stream, log colors, live recording switch, serial I/O, close.")


if __name__ == "__main__":
    main()
