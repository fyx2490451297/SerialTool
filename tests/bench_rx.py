"""Offscreen burst benchmark. Run with python tests/bench_rx.py [--frames 2000]."""

import argparse
import asyncio
import os
import sqlite3
import tempfile
import time
from itertools import product
from pathlib import Path
from unittest.mock import patch

import psutil
from PyQt6.QtCore import QSettings, QTimer
from PyQt6.QtWidgets import QApplication
from qasync import QEventLoop

from serialtool.core.models import SerialConfig
from serialtool.ui.main_window import MainWindow


class Burst:
    def __init__(self, data, baud):
        self.baud = baud
        self.total = len(data)
        self.start = None
        self.data = memoryview(data)

    @property
    def in_waiting(self):
        if self.baud:
            if self.start is None:
                self.start = time.perf_counter()
            return min(len(self.data), 1024)
        return min(len(self.data), 128)

    def read(self, size):
        if not self.data:
            time.sleep(0.005)
            return b""
        if self.baud:
            due = self.start + (self.total - len(self.data) + size) * 10 / self.baud
            time.sleep(max(0, due - time.perf_counter()))
        chunk = bytes(self.data[:size])
        self.data = self.data[size:]
        return chunk

    def close(self):
        pass


async def measure(root, data, mode, log, plot, baud=0, *, raw=False):
    window = MainWindow(QSettings(str(root / "bench.ini"), QSettings.Format.IniFormat))
    window.monitor.display_mode.setCurrentIndex(window.monitor.display_mode.findData(mode))
    window.show()
    if plot:
        window.plot_window.show()
    else:
        window.plot_window.canvas.set_paused(True)
    await asyncio.sleep(0.05)
    received = bytearray()
    done = asyncio.Event()

    def collect(direction, chunk, stamp):
        received.extend(chunk)
        if len(received) >= len(data):
            done.set()

    window.service.data_received.connect(collect)
    process = psutil.Process()
    rss = process.memory_info().rss
    start = previous = time.perf_counter()
    cpu = time.process_time()
    gap = 0.0

    def heartbeat():
        nonlocal previous, gap
        now = time.perf_counter()
        gap = max(gap, now - previous)
        previous = now

    timer = QTimer()
    timer.timeout.connect(heartbeat)
    timer.start(10)
    try:
        with patch("serial.Serial", return_value=Burst(data, baud)):
            await window.service.connect(
                SerialConfig("SIM", baud or 115200), root, record_logs=log, capture_raw=raw
            )
            await asyncio.wait_for(done.wait(), timeout=60 + len(data) * 10 / (baud or 115200))
            await window.service.disconnect()
        await asyncio.sleep(0.04)
        timer.stop()
        heartbeat()
        elapsed = previous - start
        cpu_ms = (time.process_time() - cpu) * 1000
        delta = (process.memory_info().rss - rss) / 1048576
        assert received == data
        if raw:
            db = sqlite3.connect(window.service.capture_path)
            try:
                assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
                rows = db.execute("SELECT payload FROM chunks WHERE direction='RX' ORDER BY id")
                assert b"".join(row[0] for row in rows) == data
            finally:
                db.close()
        if log:
            lines = window.logs._log_path.read_text(encoding="utf-8").splitlines()
            assert [s.split("] RX  ", 1)[1] for s in lines if "] RX  " in s] == (
                data.decode().splitlines()
            )
        print(
            f"{baud},{mode},{int(log)},{int(plot)},{len(data)},{len(received)},"
            f"{elapsed * 1000:.0f},{cpu_ms:.0f},{delta:.1f},{gap * 1000:.1f}",
            flush=True,
        )
    finally:
        timer.stop()
        window.close()
        await window.finished.wait()


async def main(root, frames, paced, raw):
    data = b"".join(f">seq:{i:08},rpm:1000,iq:1.5\n".encode() for i in range(frames))
    print("baud,mode,log,plot,input_B,rx_B,elapsed_ms,cpu_ms,rss_delta_MiB,max_tick_ms")
    with patch("serial.tools.list_ports.comports", return_value=[]):
        if paced:
            for baud in (115200, 460800, 921600, 2000000, 3000000):
                await measure(root, data, "text", True, True, baud, raw=raw)
            return
        for args in product(("text", "hex"), (False, True), (False, True)):
            await measure(root, data, *args, raw=raw)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--frames", type=int, default=2000)
    cli.add_argument("--paced", action="store_true")
    cli.add_argument("--raw", action="store_true", help="Capture and verify SQLite bytes")
    options = cli.parse_args()
    if options.frames <= 0:
        cli.error("--frames must be positive")
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)
    with loop, tempfile.TemporaryDirectory() as folder:
        loop.run_until_complete(main(Path(folder), options.frames, options.paced, options.raw))
