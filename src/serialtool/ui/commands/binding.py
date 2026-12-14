"""Editor and preset transmission share session checks, confirmation and write scheduling."""

from typing import TYPE_CHECKING

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QMessageBox

from serialtool.core.codec import encode_payload
from serialtool.core.commands import Command
from serialtool.core.models import ConnectionState, SerialToolError
from serialtool.ui.commands.editor import resolve

if TYPE_CHECKING:
    from serialtool.ui.main_window import MainWindow


class Transmission:
    def __init__(self, view: "MainWindow"):
        self.view = view
        self._session = 0
        self._sending = False
        self._repeat_job: tuple[Command, bytes] | None = None
        self._repeat_timer = QTimer(view)
        self._repeat_timer.setSingleShot(True)
        self._repeat_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._repeat_timer.timeout.connect(self._repeat_tick)
        view.monitor.commands.selected.connect(self._load_command)
        view.monitor.commands.repeat.clicked.connect(self._toggle_repeat)
        view.monitor.send_button.clicked.connect(self.request_editor)
        view.command_panel.send_requested.connect(self.request)
        view.command_panel.load_requested.connect(self.load_template)
        view.command_panel.save_requested.connect(lambda: view.command_panel.edit(self._draft()))

    def reset_session(self):
        self._session += 1
        self.stop_repeat()

    def _draft(self) -> Command:
        return Command(
            "",
            "",
            self.view.monitor.send_editor.toPlainText(),
            self.view.monitor.send_mode.currentData(),
            self.view.monitor.line_ending.currentData(),
            self.view.monitor.commands.confirm.isChecked(),
        )

    def load_template(self, cmd):
        value = resolve(self.view, cmd)
        if value:
            self._load_command(value)
            if not self.view.monitor.isVisible():
                self.view.monitor.commands.library.setChecked(False)
                self.view.monitor.send_editor.setFocus()

    def _load_command(self, cmd: Command) -> None:
        if self._repeat_job is not None:
            return
        self.view.monitor.send_editor.setPlainText(cmd.body)
        self.view.monitor.send_mode.setCurrentIndex(self.view.monitor.send_mode.findData(cmd.mode))
        self.view.monitor.line_ending.setCurrentIndex(
            self.view.monitor.line_ending.findData(cmd.ending)
        )
        self.view.monitor.commands.confirm.setChecked(cmd.confirm)
        self.view.monitor.send_editor.setFocus()

    def _send_controls(self) -> None:
        active = self._repeat_job is not None
        ready = self.view.service.state == ConnectionState.CONNECTED and not self.view._closing
        available = ready and not active and not self._sending
        self.view.monitor.send_button.setEnabled(available)
        self.view.command_panel.set_ready(available)
        self.view.command_panel.setEnabled(not active)
        self.view.monitor.commands.repeat.setEnabled(ready and (active or not self._sending))
        self.view.stop_repeat.setVisible(active)
        self.view.monitor.commands.repeat.setChecked(active)
        self.view.monitor.commands.repeat.setText("Stop" if active else "Repeat")
        for widget in (
            self.view.monitor.commands.interval,
            self.view.monitor.commands.library,
            self.view.monitor.commands.confirm,
            self.view.monitor.send_mode,
            self.view.monitor.line_ending,
            self.view.monitor.encoding_combo,
        ):
            widget.setEnabled(not active)
        self.view.monitor.commands.recent.setEnabled(
            bool(self.view.monitor.commands.history) and not active
        )
        self.view.monitor.send_editor.setReadOnly(active)

    def _prepare(self, repeat: bool, cmd: Command) -> tuple[Command, bytes] | None:
        if cmd.parameters:
            raise SerialToolError(
                "Unfilled parameters. Save this template under Commands, then select it "
                "to enter values before sending."
            )
        data = encode_payload(
            cmd.body, cmd.mode, self.view.monitor.encoding_combo.currentText(), cmd.ending
        )
        if cmd.confirm or repeat:
            prompt = f"Send {len(data)} bytes to {self.view.connection._selected_port()}?"
            if repeat:
                prompt = (
                    f"Repeat {len(data)} bytes on {self.view.connection._selected_port()} with "
                    f"{self.view.monitor.commands.interval.value()} ms "
                    "between writes until stopped?"
                )
            box = QMessageBox(self.view)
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
                return None
        return cmd, data

    def request_editor(self):
        if self.view.monitor.isVisible():
            self.request(self._draft(), template=False)

    def request(self, cmd: Command, *, template=True):
        if not self.view.monitor.send_button.isEnabled():
            return
        session = self._session
        try:
            cmd = resolve(self.view, cmd) if template else cmd
            if cmd is None or session != self._session:
                return
            prepared = self._prepare(False, cmd)
        except SerialToolError as exc:
            self.view._report_error(str(exc))
            return
        if prepared and session == self._session and not self.view._closing:
            self._sending = True
            self._send_controls()
            self.view._spawn(self._send(session, prepared))

    async def _send(self, session: int, prepared: tuple[Command, bytes]) -> None:
        try:
            if session != self._session or self._repeat_job is not None:
                return
            cmd, data = prepared
            await self.view.service.send(data)
            self.view.monitor.commands.remember(cmd)
            if self.view.monitor.clear_after_send.isChecked() and self._draft() == cmd:
                self.view.monitor.send_editor.clear()
        finally:
            self._sending = False
            self._send_controls()

    def _toggle_repeat(self) -> None:
        if self._repeat_job is not None:
            self.stop_repeat()
            return
        session = self._session
        try:
            prepared = self._prepare(True, self._draft())
            if prepared and session == self._session and not self.view._closing:
                self._repeat_job = prepared
                self._repeat_tick()
        except SerialToolError as exc:
            self.view._report_error(str(exc))
        finally:
            self._send_controls()

    def stop_repeat(self) -> None:
        self._repeat_job = None
        self._repeat_timer.stop()
        self._send_controls()

    def _repeat_tick(self) -> None:
        if self._repeat_job is not None and not self._sending:
            self._sending = True
            self.view._spawn(self._repeat_once(self._repeat_job))

    async def _repeat_once(self, job: tuple[Command, bytes]) -> None:
        try:
            if self._repeat_job is not job:
                return
            cmd, data = job
            await self.view.service.send(data)
            self.view.monitor.commands.remember(cmd)
            if self._repeat_job is job:
                self._repeat_timer.start(self.view.monitor.commands.interval.value())
        finally:
            self._sending = False
            if self._repeat_job is job and not self._repeat_timer.isActive():
                self.stop_repeat()
            self._send_controls()
