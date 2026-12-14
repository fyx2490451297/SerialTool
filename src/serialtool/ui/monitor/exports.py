import asyncio
from pathlib import Path

from PyQt6.QtWidgets import QFileDialog

from serialtool.core.plot.analysis import Snapshot, write_csv


class Exports:
    """Take immutable snapshots on the UI thread and write them in workers."""

    def __init__(self, monitor, plot, tasks, notice):
        self.monitor = monitor
        self.tasks = tasks
        self.notice = notice
        monitor.export_button.clicked.connect(self._export_view)
        plot.export_requested.connect(lambda *args: tasks.spawn(self._write_csv(*args)))

    async def _write_csv(self, path: Path, basis: str, unit: str, snapshot: Snapshot) -> None:
        await asyncio.to_thread(write_csv, path, basis, unit, snapshot)
        self.notice(f"Plot exported: {path}", 5000)

    def _export_view(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(
            self.monitor, "Export current view", "serial_view.txt", "Text files (*.txt)"
        )
        if filename:
            self.monitor.terminal.flush()
            self.tasks.spawn(
                self._write_export(Path(filename), self.monitor.terminal.toPlainText())
            )

    async def _write_export(self, path: Path, content: str) -> None:
        await asyncio.to_thread(path.write_text, content, encoding="utf-8")
        self.notice(f"View exported: {path}")
