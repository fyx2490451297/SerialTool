"""Translate editor gestures to write requests and render transmission state."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMessageBox

from serialtool.core.commands import Command
from serialtool.core.models import SerialToolError
from serialtool.ui.commands.editor import resolve


class SendBinding:
    def __init__(self, tx, monitor, panel, stop, port, report):
        self.tx = tx
        self.monitor = monitor
        self.panel = panel
        self.stop = stop
        self.port = port
        self.report = report
        tx.changed.connect(self._send_controls)
        tx.sent.connect(self._sent)
        monitor.commands.selected.connect(self._load_command)
        monitor.commands.repeat.clicked.connect(self._toggle_repeat)
        monitor.send_button.clicked.connect(self.request_editor)
        panel.send_requested.connect(self.request)
        panel.load_requested.connect(self.load_template)
        panel.save_requested.connect(lambda: panel.edit(self._draft()))

    def _draft(self) -> Command:
        return Command(
            "",
            "",
            self.monitor.send_editor.toPlainText(),
            self.monitor.send_mode.currentData(),
            self.monitor.line_ending.currentData(),
            self.monitor.commands.confirm.isChecked(),
        )

    def load_template(self, cmd):
        value = resolve(self.monitor, cmd)
        if value:
            self._load_command(value)
            if not self.monitor.isVisible():
                self.monitor.commands.library.setChecked(False)
                self.monitor.send_editor.setFocus()

    def _load_command(self, cmd: Command) -> None:
        if self.tx.repeating:
            return
        self.monitor.send_editor.setPlainText(cmd.body)
        self.monitor.send_mode.setCurrentIndex(self.monitor.send_mode.findData(cmd.mode))
        self.monitor.line_ending.setCurrentIndex(self.monitor.line_ending.findData(cmd.ending))
        self.monitor.commands.confirm.setChecked(cmd.confirm)
        self.monitor.send_editor.setFocus()

    def _send_controls(self) -> None:
        active = self.tx.repeating
        available = self.tx.available
        self.monitor.send_button.setEnabled(available)
        self.panel.set_ready(available)
        self.panel.setEnabled(not active)
        self.monitor.commands.repeat.setEnabled(active or available)
        self.stop.setVisible(active)
        self.monitor.commands.repeat.setChecked(active)
        self.monitor.commands.repeat.setText("Stop" if active else "Repeat")
        for widget in (
            self.monitor.commands.interval,
            self.monitor.commands.library,
            self.monitor.commands.confirm,
            self.monitor.send_mode,
            self.monitor.line_ending,
            self.monitor.encoding_combo,
        ):
            widget.setEnabled(not active)
        self.monitor.commands.recent.setEnabled(bool(self.monitor.commands.history) and not active)
        self.monitor.send_editor.setReadOnly(active)

    def _sent(self, job):
        self.monitor.commands.remember(job.command)
        if not job.interval and self.monitor.clear_after_send.isChecked():
            if self._draft() == job.command:
                self.monitor.send_editor.clear()

    def request_editor(self):
        if self.monitor.isVisible():
            self.request(self._draft(), template=False)

    def _toggle_repeat(self):
        if self.tx.repeating:
            self.tx.stop_repeat()
        else:
            self.request(self._draft(), template=False, repeat=True)
            self._send_controls()

    def request(self, cmd, *, template=True, repeat=False):
        if not self.tx.available:
            return
        session = self.tx.session
        if template:
            cmd = resolve(self.panel, cmd)
        if cmd is None or session != self.tx.session:
            return
        try:
            job = self.tx.prepare(
                cmd,
                self.monitor.encoding_combo.currentText(),
                self.monitor.commands.interval.value() if repeat else 0,
            )
        except SerialToolError as exc:
            self.report(str(exc))
            return
        if cmd.confirm or repeat:
            prompt = f"Send {len(job.payload)} bytes to {self.port()}?"
            if repeat:
                prompt = (
                    f"Repeat {len(job.payload)} bytes on {self.port()} with "
                    f"{job.interval} ms "
                    "between writes until stopped?"
                )
            box = QMessageBox(self.monitor)
            box.setWindowTitle("Confirm transmission")
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setText(prompt)
            box.setInformativeText(
                f"{cmd.mode.upper()} · {cmd.ending.upper()}\n"
                + cmd.body[:200]
                + ("…" if len(cmd.body) > 200 else "")
            )
            buttons = QMessageBox.StandardButton
            box.setStandardButtons(buttons.Yes | buttons.No)
            box.setDefaultButton(buttons.No)
            if box.exec() != buttons.Yes:
                return
        self.tx.submit(job)
