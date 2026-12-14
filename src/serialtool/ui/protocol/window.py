"""Project-scoped binary RX settings, isolated offline validation and live readings."""

from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from serialtool.core.binary import ROLES, TYPES, BinaryParser, Field, Protocol
from serialtool.core.models import SerialToolError
from serialtool.ui.common.theme import apply_window_titlebar_theme

SAMPLE = "AA 55 07 01 D2 04 83 FF 6A 09 05 8D 0D 0A"


def choices(items):
    combo = QComboBox()
    for key, label in items:
        combo.addItem(label, key)
    return combo


def text_label():
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def summary(parser):
    s = parser.stats
    return (
        f"Valid {s.valid}    CRC errors {s.crc}    Length {s.length}    Tail {s.tail}    "
        f"Truncated {s.truncated}    Invalid values {s.invalid}\n"
        f"Gaps {s.gaps}    Missing {s.missing}    Wraps {s.wraps}    Duplicates {s.duplicates}    "
        f"Backward {s.backward}    Skipped bytes {s.noise}    Pending {parser.pending}"
    )


def readings(parser):
    if not parser.latest:
        return ""
    rows = [f"{'Field':<20}{'Type':<8}{'Role':<10}{'Raw':>16}    Scaled"]
    for f in parser.protocol.fields:
        rows.append(
            f"{f.name:<20}{f.kind:<8}{f.role:<10}{parser.raw[f.name]:>16}    "
            f"{parser.latest[f.name]:.10g} {f.unit}"
        )
    return "\n".join(rows)


class ProtocolWindow(QWidget):
    applied = pyqtSignal()
    recovered = pyqtSignal(object)

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("SerialTool · Binary protocol")
        area = self.screen().availableGeometry()
        self.resize(min(880, area.width() - 16), min(620, area.height() - 48))
        self.active = False
        self.parser = BinaryParser(Protocol())
        self.idle = QTimer(self)
        self.idle.setSingleShot(True)
        self.idle.setTimerType(Qt.TimerType.PreciseTimer)
        self.idle.timeout.connect(self._expire)
        self.refresh = QTimer(self)
        self.refresh.setInterval(200)
        self.refresh.timeout.connect(self._update_live)

        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        self.enable = QCheckBox("Binary RX")
        head.addWidget(self.enable)
        head.addStretch()
        for title, fn in (
            ("Example", self._example),
            ("Import JSON", self._import),
            ("Export JSON", self._export),
            ("Revert", self.revert),
        ):
            button = QPushButton(title)
            button.clicked.connect(fn)
            head.addWidget(button)
        layout.addLayout(head)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self._build_editor()
        self._build_test()
        live = QWidget()
        self.tabs.addTab(live, "Live RX")
        live_layout = QVBoxLayout(live)
        self.counters = text_label()
        live_layout.addWidget(self.counters)
        self.values = QPlainTextEdit()
        self.values.setReadOnly(True)
        self.values.setObjectName("terminal")
        self.values.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.values.setPlaceholderText("Waiting for a valid RX frame…")
        live_layout.addWidget(self.values)
        foot = QHBoxLayout()
        self.notice = text_label()
        foot.addWidget(self.notice, 1)
        self.apply_button = QPushButton("Apply")
        self.apply_button.setObjectName("primary")
        self.apply_button.setToolTip("Switch RX source and reset plot history and counters")
        self.apply_button.clicked.connect(self.apply)
        foot.addWidget(self.apply_button)
        layout.addLayout(foot)
        self.revert()

    def _build_editor(self):
        page = QWidget()
        self.tabs.addTab(page, "Frame and fields")
        layout = QVBoxLayout(page)
        grid = QGridLayout()
        self.header = QLineEdit()
        self.tail = QLineEdit()
        self.length = choices([(0, "Fixed"), (1, "u8"), (2, "u16")])
        self.fixed_size = QLineEdit()
        self.length.currentIndexChanged.connect(
            lambda: self.fixed_size.setEnabled(self.length.currentData() == 0)
        )
        self.maximum = QLineEdit()
        self.timeout = QLineEdit()
        self.timeout.setToolTip("0 disables idle recovery. Disconnect always ends partial frames.")
        orders = [("little", "Little"), ("big", "Big")]
        self.order = choices(orders)
        self.crc_order = choices(orders)
        self.crc = choices(
            [("crc8", "8 · SMBUS"), ("crc16", "16 · MODBUS"), ("crc32", "32 · ISO-HDLC")]
        )
        self.coverage = choices(
            [("payload", "Payload"), ("body", "Len + payload"), ("full", "Head + body")]
        )
        for i, (title, control) in enumerate(
            (
                ("Header HEX", self.header),
                ("Tail HEX", self.tail),
                ("Length", self.length),
                ("Fixed bytes", self.fixed_size),
                ("Max frame", self.maximum),
                ("Idle ms", self.timeout),
                ("Byte order", self.order),
                ("CRC", self.crc),
                ("CRC order", self.crc_order),
                ("CRC input", self.coverage),
            )
        ):
            row, col = divmod(i, 3)
            grid.addWidget(QLabel(title), row, col * 2)
            grid.addWidget(control, row, col * 2 + 1)
        for col in (1, 3, 5):
            grid.setColumnStretch(col, 1)
        layout.addLayout(grid)
        line = QHBoxLayout()
        hint = text_label()
        hint.setText(
            "Header → [payload length] → payload → CRC → optional tail. Payload offsets from 0."
        )
        line.addWidget(hint, 1)
        add = QPushButton("+ Field")
        add.clicked.connect(lambda: self._add(Field("field", 0, "u8")))
        remove = QPushButton("Remove")
        remove.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        line.addWidget(add)
        line.addWidget(remove)
        layout.addLayout(line)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Name", "Offset", "Type", "Gain", "Unit", "Role"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setMinimumHeight(120)
        layout.addWidget(self.table, 1)
        tip = text_label()
        tip.setText("plot: chart · value: live only · seq: counter · time: X (ticks, µs, ms, s)")
        layout.addWidget(tip)

    def _build_test(self):
        page = QWidget()
        self.tabs.addTab(page, "Test HEX")
        layout = QVBoxLayout(page)
        hint = text_label()
        hint.setText("Test the draft locally. No serial writes or changes to live counters.")
        layout.addWidget(hint)
        self.test_data = QPlainTextEdit(SAMPLE)
        layout.addWidget(self.test_data, 1)
        test = QPushButton("Decode locally")
        test.clicked.connect(self.preview)
        layout.addWidget(test)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setObjectName("terminal")
        layout.addWidget(self.result, 2)

    def _add(self, f):
        row = self.table.rowCount()
        if row >= 32:
            self.notice.setText("Maximum 32 fields.")
            return
        self.table.insertRow(row)
        for col, value in ((0, f.name), (1, f.offset), (3, f.gain), (4, f.unit)):
            self.table.setItem(row, col, QTableWidgetItem(str(value)))
        for col, options, value in ((2, TYPES, f.kind), (5, ROLES, f.role)):
            box = QComboBox()
            box.addItems(list(options))
            box.setCurrentText(value)
            self.table.setCellWidget(row, col, box)
        self.table.setCurrentCell(row, 0)

    def populate(self, cfg):
        self.header.setText(cfg.header)
        self.tail.setText(cfg.tail)
        for edit, value in (
            (self.fixed_size, cfg.size),
            (self.maximum, cfg.max_frame),
            (self.timeout, cfg.idle_ms),
        ):
            edit.setText(str(value))
        for combo, value in (
            (self.length, cfg.length_bytes),
            (self.order, cfg.order),
            (self.crc_order, cfg.crc_order),
            (self.crc, cfg.crc),
            (self.coverage, cfg.coverage),
        ):
            combo.setCurrentIndex(combo.findData(value))
        self.fixed_size.setEnabled(not cfg.length_bytes)
        self.table.setRowCount(0)
        for f in cfg.fields:
            self._add(f)
        self.table.scrollToTop()
        self.result.clear()

    def draft(self):
        fields = []
        for row in range(self.table.rowCount()):
            name, offset, gain, unit = (
                self.table.item(row, col).text().strip() for col in (0, 1, 3, 4)
            )
            fields.append(
                Field(
                    name,
                    int(offset),
                    self.table.cellWidget(row, 2).currentText(),
                    float(gain),
                    unit,
                    self.table.cellWidget(row, 5).currentText(),
                )
            )
        return Protocol(
            header=self.header.text(),
            tail=self.tail.text(),
            length_bytes=self.length.currentData(),
            size=int(self.fixed_size.text() or "1")
            if self.length.currentData()
            else int(self.fixed_size.text()),
            max_frame=int(self.maximum.text()),
            idle_ms=int(self.timeout.text()),
            order=self.order.currentData(),
            crc=self.crc.currentData(),
            crc_order=self.crc_order.currentData(),
            coverage=self.coverage.currentData(),
            fields=tuple(fields),
        )

    def _example(self):
        self.populate(Protocol())
        self.test_data.setPlainText(SAMPLE)
        self.notice.setText("Example loaded into draft. Test HEX or apply to use.")

    def preview(self):
        try:
            parser = BinaryParser(self.draft())
            text = self.test_data.toPlainText()
            if len(text) > 262144:
                raise ValueError("Test input is limited to 256 KiB of HEX text.")
            parser.feed(bytes.fromhex(text))
            parser.finish()
            self.result.setPlainText(summary(parser) + "\n\nLast valid frame\n" + readings(parser))
        except ValueError as exc:
            self.result.setPlainText(f"Invalid input: {exc}")

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import protocol", "", "JSON (*.json)")
        if not path:
            return
        try:
            with Path(path).open("rb") as stream:
                data = stream.read(65537)
            if len(data) > 65536:
                raise ValueError("Protocol file exceeds 64 KiB.")
            self.populate(Protocol.from_json(data.decode("utf-8-sig")))
            self.notice.setText("Draft imported. Apply to activate.")
        except (OSError, ValueError) as exc:
            self.notice.setText(f"Import failed: {exc}")

    def _export(self):
        try:
            data = self.draft().to_json()
            path, _ = QFileDialog.getSaveFileName(
                self, "Export protocol", "protocol.json", "JSON (*.json)"
            )
            if path:
                Path(path).write_text(data, encoding="utf-8")
                self.notice.setText("Draft exported.")
        except (OSError, ValueError) as exc:
            self.notice.setText(f"Export failed: {exc}")

    def load_project(self, settings):
        self.settings = settings
        self.idle.stop()
        self.active = settings.value("binary/enabled", False, type=bool)
        try:
            cfg = Protocol.from_json(
                settings.value("binary/config", Protocol().to_json(), type=str)
            )
        except ValueError:
            self.active = False
            self.parser = BinaryParser(Protocol())
            self.revert()
            self.notice.setText("Invalid saved protocol. Using text RX.")
        else:
            self.parser = BinaryParser(cfg)
            self.revert()
        self.test_data.setPlainText(SAMPLE)
        self.tabs.setCurrentIndex(0)
        self._update_live()

    def revert(self):
        self.enable.setChecked(self.active)
        self.populate(self.parser.protocol)
        self.notice.setText(
            "Apply changes to restart binary RX."
            if self.active
            else "Text RX active. Check Binary RX and apply to switch."
        )

    def apply(self):
        previous = self.active
        try:
            cfg = self.draft()
            self.settings.setValue("binary/config", cfg.to_json())
            self.settings.setValue("binary/enabled", self.enable.isChecked())
            self.settings.check_saved()
        except (ValueError, SerialToolError) as exc:
            self.notice.setText(f"Not applied: {exc}")
            return
        self.idle.stop()
        self.active = self.enable.isChecked()
        self.parser = BinaryParser(cfg)
        if self.active or previous:
            self.applied.emit()
        self._update_live()
        self.notice.setText(
            "Binary RX active · see Live RX and Plot" if self.active else "Text RX active"
        )

    def start_session(self):
        self.idle.stop()
        self.parser = BinaryParser(self.parser.protocol)
        self._update_live()

    def feed(self, data):
        points = self.parser.feed(data)
        timeout = self.parser.protocol.idle_ms
        if self.parser.pending and timeout:
            self.idle.start(timeout)
        else:
            self.idle.stop()
        return points

    def _expire(self):
        self.idle.stop()
        points = self.parser.finish()
        if points:
            self.recovered.emit(points)
        self._update_live()

    def finish(self):
        if self.active:
            self._expire()

    def _update_live(self):
        line = summary(self.parser)
        if self.counters.text() != line:
            self.counters.setText(line)
        text = readings(self.parser) if self.active else "Binary RX is off."
        if self.values.toPlainText() != text:
            scroll = self.values.verticalScrollBar()
            pos = scroll.value()
            self.values.setPlainText(text)
            scroll.setValue(pos)

    def showEvent(self, event):
        super().showEvent(event)
        apply_window_titlebar_theme(self, self.parent()._theme)
        self._update_live()
        self.refresh.start()

    def hideEvent(self, event):
        self.refresh.stop()
        super().hideEvent(event)
