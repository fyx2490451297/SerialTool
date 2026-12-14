"""Incremental RX/TX display, batching and bounded terminal history."""

from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import QPlainTextEdit

from serialtool.core.codec import DisplayDecoder, visible_controls
from serialtool.services.journal import timestamp
from serialtool.ui.monitor.highlighter import LogHighlighter


class Terminal(QPlainTextEdit):
    refreshed = pyqtSignal()

    def __init__(self, theme, display_mode, encoding, pause, timestamps, autoscroll):
        super().__init__()
        self._theme = theme
        self.display_mode = display_mode
        self.encoding_combo = encoding
        self.pause = pause
        self.timestamps = timestamps
        self.autoscroll = autoscroll
        self._decoders = {"RX": DisplayDecoder(), "TX": DisplayDecoder()}
        self._pending_text: list[str] = []
        self._pending_size = 0
        self._pending_color = ""
        self._pending_start = False
        self._display_timer = QTimer(self)
        self._display_timer.setSingleShot(True)
        self._display_timer.setInterval(25)
        self._display_timer.timeout.connect(self.flush)
        self._active_text_direction: str | None = None
        self.setObjectName("terminal")
        self.setReadOnly(True)
        self.setMaximumBlockCount(10000)
        self.setUndoRedoEnabled(False)
        self._log_highlighter = LogHighlighter(self.document(), self._theme.log_level_colors)
        self.setPlaceholderText(
            "Waiting for a serial connection...\n\n"
            '1. Select a port and baud rate, then click "Connect"\n'
            "2. Type below and press Ctrl+Enter to send\n"
            '3. To save logs, tick "Record log" on the left\n\n'
            "No device? Check the driver, USB cable and Device Manager, then refresh."
        )

    def apply_theme(self, theme):
        self._theme = theme
        self._log_highlighter.set_colors(theme.log_level_colors)

    def finish(self):
        if self.display_mode.currentData() == "text" and not self.pause.isChecked():
            for direction, decoder in self._decoders.items():
                tail = decoder.decode(b"", final=True)
                if tail:
                    self._append_stream(direction, tail, timestamp())

    def feed(self, direction: str, data: bytes, recorded_at: str):
        if not self._display_timer.isActive():
            self._display_timer.start()
        if self.pause.isChecked():
            return
        if self.display_mode.currentData() == "hex":
            prefix = self._data_prefix(direction, recorded_at)
            color = self._theme.rx_color if direction == "RX" else self._theme.tx_color
            self.append_record(prefix + data.hex(" ").upper(), color)
        else:
            text = self._decoders[direction].decode(data)
            if text:
                self._append_stream(direction, visible_controls(text), recorded_at)

    def _data_prefix(self, direction: str, recorded_at: str) -> str:
        clock = recorded_at[11:23]
        prefix = f"[{clock}] " if self.timestamps.isChecked() else ""
        return prefix + f"{direction}  "

    def _append_stream(self, direction: str, text: str, recorded_at: str) -> None:
        prefix = self._data_prefix(direction, recorded_at)
        start_record = self._active_text_direction != direction
        line_start = start_record
        fragments = text.split("\n")
        output = []
        for index, fragment in enumerate(fragments):
            if not fragment and index == len(fragments) - 1:
                break
            if line_start:
                output.append(prefix)
            output.append(fragment)
            if index < len(fragments) - 1:
                output.append("\n")
                line_start = True
            else:
                line_start = False
        self._active_text_direction = None if line_start else direction
        color = self._theme.rx_color if direction == "RX" else self._theme.tx_color
        self._write_display("".join(output), color, start_record=start_record)

    def append_record(self, text: str, color: str) -> None:
        self._write_display(text, color, start_record=True)
        self._active_text_direction = None

    def _write_display(self, text: str, color: str, *, start_record: bool) -> None:
        if not text:
            return
        if self._pending_text and color != self._pending_color:
            self.flush()
        if not self._pending_text:
            self._pending_start = start_record
            self._pending_color = color
        elif start_record and not self._pending_text[-1].endswith("\n"):
            self._pending_text.append("\n")
            self._pending_size += 1
        self._pending_text.append(text)
        self._pending_size += len(text)
        if self._pending_size >= 8192:
            self.flush()
        elif not self._display_timer.isActive():
            self._display_timer.start()

    def flush(self) -> None:
        self._display_timer.stop()
        self.refreshed.emit()
        if not self._pending_text:
            return
        text = "".join(self._pending_text)
        self._pending_text.clear()
        self._pending_size = 0
        start_record = self._pending_start
        color = self._pending_color
        scrollbar = self.verticalScrollBar()
        position = scrollbar.value()
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if start_record and cursor.block().length() > 1:
            cursor.insertBlock()
        char_format = QTextCharFormat()
        char_format.setForeground(QColor(color))
        cursor.insertText(text, char_format)
        excess = self.document().characterCount() - 2_000_000
        if excess > 0:
            trim = QTextCursor(self.document())
            trim.setPosition(0)
            trim.setPosition(excess, QTextCursor.MoveMode.KeepAnchor)
            trim.removeSelectedText()
        if self.autoscroll.isChecked():
            scrollbar.setValue(scrollbar.maximum())
        else:
            scrollbar.setValue(position)

    def reset_decoders(self) -> None:
        for decoder in self._decoders.values():
            decoder.reset(self.encoding_combo.currentText())
        self._active_text_direction = None
