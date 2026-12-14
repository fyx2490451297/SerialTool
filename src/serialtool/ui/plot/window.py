"""Standalone real-time serial waveform plot window rendered with PyQt6 QPainter."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, replace
from pathlib import Path

from PyQt6.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QCloseEvent,
    QColor,
    QPainter,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from serialtool.core.binary import Protocol
from serialtool.core.plot.analysis import Scale, Snapshot, measure
from serialtool.core.plot.axis import PlotAxis
from serialtool.core.plot.parser import PlotPoint
from serialtool.ui.common.theme import (
    DEFAULT_THEME,
    Theme,
    apply_window_titlebar_theme,
    get_theme,
    load_tinted_icon,
)
from serialtool.ui.plot.canvas import PlotCanvas, PlotSeries, format_tick

WINDOW_SIZE_OPTIONS = (100, 200, 500, 1000, 2000)


def _color_dot_icon(color: str, size: int = 10) -> QPixmap:
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2.0)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(QRectF(1, 1, size - 2, size - 2))
    painter.end()
    return pixmap


class PlotWindow(QWidget):
    """Independent, resizable real-time waveform viewer."""

    export_requested = pyqtSignal(object, str, str, object)

    def __init__(self, theme: Theme | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self._theme = theme or get_theme(DEFAULT_THEME)
        self._allow_close = False
        self._legend_buttons: dict[str, QPushButton] = {}
        self._scales: dict[str, Scale] = {}
        self._plot_key = "plot/"
        self._binary_fields = {}
        self._time_field = None

        self.setWindowTitle("SerialTool · Plot")
        self.resize(QSize(980, 640).boundedTo(self.screen().availableSize() - QSize(12, 44)))
        self.setMinimumSize(560, 360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        points_label = QLabel("Window")
        points_label.setObjectName("muted")
        self.window_combo = QComboBox()
        self.window_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.window_combo.setMinimumWidth(116)
        for size in WINDOW_SIZE_OPTIONS:
            self.window_combo.addItem(f"{size} pts", size)
        self.window_combo.setCurrentIndex(WINDOW_SIZE_OPTIONS.index(500))
        self.window_combo.currentIndexChanged.connect(self._on_window_size_changed)

        self.auto_y_button = QPushButton("Auto-Y")
        self.auto_y_button.setObjectName("pill")
        self.auto_y_button.setCheckable(True)
        self.auto_y_button.setChecked(True)
        self.auto_y_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auto_y_button.toggled.connect(self._on_auto_y_toggled)

        self.pause_button = QPushButton("Pause")
        self.pause_button.setObjectName("pill")
        self.pause_button.setCheckable(True)
        self.pause_button.setChecked(False)
        self.pause_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_button.toggled.connect(self._on_pause_toggled)

        self.clear_button = QPushButton("Clear")
        self.clear_button.setIconSize(QSize(14, 14))
        self.clear_button.clicked.connect(self.clear)

        toolbar.addWidget(points_label)
        toolbar.addWidget(self.window_combo)
        toolbar.addWidget(self.auto_y_button)
        toolbar.addWidget(self.pause_button)
        toolbar.addStretch()
        self.background = QCheckBox("Background")
        self.background.setChecked(True)
        self.background.setToolTip("Parse RX even when Plot is hidden")
        self.keep_history = QCheckBox("Keep on reconnect")
        toolbar.addWidget(self.background)
        toolbar.addWidget(self.keep_history)
        toolbar.addSpacing(8)
        toolbar.addWidget(self.clear_button)
        layout.addLayout(toolbar)

        clock = QHBoxLayout()
        self.mode = QComboBox()
        for label, key in (
            ("Auto", "auto"),
            ("Frame", "frame"),
            ("Host (ms)", "host"),
            ("Device", "device"),
        ):
            self.mode.addItem(label, key)
        self.mode.setToolTip("Auto locks to the first sample. Changing axis clears history.")
        self.unit = QComboBox()
        self.unit.addItems(["ticks", "µs", "ms", "s"])
        self.unit.setToolTip("Unit of incoming device timestamps (one tick per unit)")
        self.wrap = QComboBox()
        self.wrap.addItem("No unwrap", None)
        for bits in (8, 16, 24, 32):
            self.wrap.addItem(f"{bits}-bit", 1 << bits)
        self.wrap.setToolTip("Counter modulus in input units. Changing it clears history.")
        clock.addWidget(QLabel("X"))
        for combo in (self.mode, self.unit, self.wrap):
            clock.addWidget(combo)
            combo.currentIndexChanged.connect(self.clear)
        clock.addStretch()
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setToolTip(
            "Skipped: channel limit (32), name over 64 characters, "
            "or missing/out-of-range device timestamp"
        )
        clock.addWidget(self.status)
        layout.addLayout(clock)

        self._legend_container = QWidget()
        self._legend_layout = QHBoxLayout(self._legend_container)
        self._legend_layout.setContentsMargins(0, 0, 0, 0)
        self._legend_layout.setSpacing(8)
        self._legend_layout.addStretch()

        self._legend_scroll = QScrollArea()
        self._legend_scroll.setWidgetResizable(True)
        self._legend_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._legend_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._legend_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._legend_scroll.setFixedHeight(41)
        self._legend_scroll.setWidget(self._legend_container)
        self._legend_scroll.hide()
        layout.addWidget(self._legend_scroll)

        self.canvas = PlotCanvas(self._theme, self)
        layout.addWidget(self.canvas, 1)
        self._build_analysis(layout)

        self._legend_timer = QTimer(self)
        self._legend_timer.setInterval(120)
        self._legend_timer.timeout.connect(self._refresh_legend_values)
        self._legend_timer.start()

        self.apply_theme(self._theme)
        self._update_status()

    def _build_analysis(self, layout):
        row = QHBoxLayout()
        self.channel = QComboBox()
        self.channel.setMinimumContentsLength(9)
        self.channel.setMaximumWidth(180)
        self.channel.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.channel.currentTextChanged.connect(self._select_channel)
        self.settings_button = QPushButton("Scale…")
        self.settings_button.clicked.connect(self._configure)
        self.measure_button = QPushButton("A / B")
        self.measure_button.setObjectName("pill")
        self.measure_button.setCheckable(True)
        self.measure_button.toggled.connect(self._toggle_measure)
        self.reset_button = QPushButton("Reset cursors")
        self.reset_button.clicked.connect(self.canvas.reset_selection)
        self.fit_button = QPushButton("Fit X")
        self.fit_button.clicked.connect(self._fit_x)
        self.csv_button = QPushButton("Export CSV")
        self.csv_button.clicked.connect(self._export_csv)
        self.csv_button.setToolTip("Export all retained channels, including hidden ones")
        for widget in (
            self.channel,
            self.settings_button,
            self.measure_button,
            self.reset_button,
            self.fit_button,
        ):
            row.addWidget(widget)
        row.addStretch()
        row.addWidget(self.csv_button)
        layout.addLayout(row)
        self.readout = QLabel()
        self.readout.setTextFormat(Qt.TextFormat.PlainText)
        self.readout.setWordWrap(True)
        self.readout.setObjectName("muted")
        self.readout.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.readout)
        self.canvas.freeze_requested.connect(lambda: self.pause_button.setChecked(True))
        self.canvas.live_requested.connect(lambda: self.pause_button.setChecked(False))
        self.canvas.selection_changed.connect(self._measurement)
        self._measurement()

    def _fit_x(self):
        self.canvas.view = None
        self.canvas.update()

    def _select_channel(self, name):
        self.canvas.channel = name
        if self.canvas.measuring and name in self._legend_buttons:
            self._legend_buttons[name].setChecked(True)
        self.canvas.reset_selection()

    def _toggle_measure(self, enabled):
        if enabled:
            self.pause_button.setChecked(True)
            button = self._legend_buttons.get(self.channel.currentText())
            if button:
                button.setChecked(True)
        self.canvas.measuring = enabled
        self.canvas.reset_selection()

    def _x_unit(self):
        return {"frame": "frame", "host": "ms", "device": self.unit.currentText()}.get(
            self.canvas.axis.active, ""
        )

    def _measurement(self):
        series = self.canvas.series.get(self.channel.currentText())
        self.settings_button.setEnabled(series is not None)
        self.measure_button.setEnabled(series is not None)
        self.csv_button.setEnabled(bool(self.canvas.series))
        self.reset_button.setVisible(self.canvas.measuring)
        if not self.canvas.measuring:
            self.readout.setText("Wheel to zoom · Drag to pan · Double-click to follow live data")
            return
        if not series or not series.samples:
            self.readout.setText("No samples in this snapshot. Resume live capture.")
            return
        xs = self.canvas.cursors
        if len(xs) < 2:
            self.readout.setText(
                "Click to set A, then B · Drag to adjust · Middle-drag to pan"
                if not xs
                else f"A = {xs[0]:.12g} · Click to set B"
            )
            return
        a, b = (series.nearest(x) for x in xs)
        if a.segment != b.segment:
            self.readout.setText("Different segments · Select two samples within one segment.")
            return
        scale = series.scale
        stats = measure(series.samples, scale, a.x, b.x)
        if stats is None:
            self.readout.setText("No finite measurement · Check channel scaling.")
            return
        av, bv = scale.apply(a.raw), scale.apply(b.raw)
        label = "Δframes" if self.canvas.axis.active == "frame" else "Δt"
        if self._x_unit() == "ticks":
            label = "ΔX"
        unit = "" if label == "Δframes" else self._x_unit()
        self.readout.setText(
            f"A ({a.x:.12g}, {av:.6g})    B ({b.x:.12g}, {bv:.6g})    "
            f"{label} {b.x - a.x:.8g} {unit}    ΔY {bv - av:.6g} {scale.unit}\n"
            f"N {stats.count}    Min {stats.low:.6g}    Max {stats.high:.6g}    "
            f"Mean {stats.mean:.6g}    RMS {stats.rms:.6g}    P–P {stats.peak:.6g} {scale.unit}"
        )

    def _configure(self):
        series = self.canvas.series.get(self.channel.currentText())
        if not series:
            return
        dlg = QDialog(self)
        dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dlg.setWindowTitle(f"Display scale · {series.name}")
        form = QFormLayout(dlg)
        scale = series.scale
        side = QComboBox()
        side.addItems(["Left", "Right"])
        side.setCurrentIndex(int(scale.right))
        unit = QLineEdit(scale.unit)
        unit.setMaxLength(16)
        gain = QLineEdit(str(scale.gain))
        offset = QLineEdit(str(scale.offset))
        source = self._binary_fields.get(series.name)
        if source:
            for widget in (unit, gain):
                widget.setReadOnly(True)
                widget.setToolTip("Configured in Protocol → Frame & fields")
        color = QPushButton(scale.color or "Theme default")

        def pick():
            choice = QColorDialog.getColor(QColor(self.canvas.color(series)), dlg)
            if choice.isValid():
                color.setText(choice.name())

        color.clicked.connect(pick)
        for label, widget in (
            ("Y axis", side),
            ("Unit", unit),
            ("Gain", gain),
            ("Offset", offset),
            ("Color", color),
        ):
            form.addRow(label, widget)
        form.addRow(QLabel("Displayed value = raw × gain + offset"))
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Reset
        )
        form.addRow(buttons)

        def reset():
            side.setCurrentIndex(0)
            unit.setText(source.unit if source else "")
            gain.setText(str(source.gain) if source else "1")
            offset.setText("0")
            color.setText("Theme default")

        def apply():
            try:
                g, o = float(gain.text()), float(offset.text())
                if not math.isfinite(g) or not math.isfinite(o):
                    raise ValueError
            except ValueError:
                QMessageBox.warning(
                    dlg, "Invalid scale", "Enter finite numbers for gain and offset."
                )
                return
            if self.canvas.series.get(series.name) is series:
                self.set_scale(
                    series.name,
                    Scale(
                        unit.text().strip(),
                        g,
                        o,
                        bool(side.currentIndex()),
                        color.text() if color.text().startswith("#") else "",
                    ),
                )
            dlg.accept()

        buttons.button(QDialogButtonBox.StandardButton.Reset).clicked.connect(reset)
        buttons.accepted.connect(apply)
        buttons.rejected.connect(dlg.reject)
        dlg.open()

    def save_project(self, settings):
        for name in ("mode", "unit", "wrap", "window_combo"):
            settings.setValue(self._plot_key + name, getattr(self, name).currentIndex())
        for name in ("auto_y_button", "background", "keep_history"):
            settings.setValue(self._plot_key + name, getattr(self, name).isChecked())
        settings.setValue(
            self._plot_key + "scales", json.dumps({k: asdict(v) for k, v in self._scales.items()})
        )

    def load_project(self, settings, protocol: Protocol | None = None):
        self._plot_key = "binary/plot/" if protocol else "plot/"
        fields = protocol.fields if protocol else ()
        self._binary_fields = {f.name: f for f in fields if f.role == "plot"}
        self._time_field = next((f for f in fields if f.role == "time"), None)
        self.clear()
        self._scales.clear()
        for name, default in (("mode", 0), ("unit", 0), ("wrap", 0), ("window_combo", 2)):
            widget = getattr(self, name)
            index = settings.value(self._plot_key + name, default, type=int)
            widget.setCurrentIndex(index if 0 <= index < widget.count() else default)
        device_available = protocol is None or self._time_field is not None
        self.mode.model().item(self.mode.findData("device")).setEnabled(device_available)
        if not device_available and self.mode.currentData() == "device":
            self.mode.setCurrentIndex(0)
        if self._time_field:
            self.unit.setCurrentText(self._time_field.unit or "ticks")
            if self._time_field.gain != 1:
                self.wrap.setCurrentIndex(0)
        self._update_status()
        for name in ("auto_y_button", "background", "keep_history"):
            getattr(self, name).setChecked(
                settings.value(self._plot_key + name, name != "keep_history", type=bool)
            )
        try:
            saved = json.loads(settings.value(self._plot_key + "scales", "{}", type=str))
            for channel, config in saved.items():
                scale = Scale(**config)
                if (
                    isinstance(scale.unit, str)
                    and isinstance(scale.color, str)
                    and isinstance(scale.right, bool)
                    and math.isfinite(scale.gain)
                    and math.isfinite(scale.offset)
                ):
                    self._scales[channel] = scale
        except (ValueError, TypeError, AttributeError, OverflowError):
            self._scales.clear()

    def set_scale(self, name, scale):
        if scale == Scale():
            self._scales.pop(name, None)
        else:
            self._scales[name] = scale
        series = self.canvas.series[name]
        series.scale = scale
        self.canvas.set_auto_y(self.auto_y_button.isChecked())
        self._apply_legend_dot(self._legend_buttons[name], series)
        self._refresh_legend_values()
        self._measurement()

    def snapshot(self) -> Snapshot:
        return {
            name: (s.scale, tuple(s.samples)) for name, s in self.canvas.series.items() if s.samples
        }

    def _export_csv(self):
        data = self.snapshot()
        if not data:
            return
        basis, unit = self.canvas.axis.active, self._x_unit()
        filename, _ = QFileDialog.getSaveFileName(self, "Export plot", "plot.csv", "CSV (*.csv)")
        if filename:
            self.export_requested.emit(Path(filename), basis, unit, data)

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.setStyleSheet(theme.stylesheet)
        self.clear_button.setIcon(load_tinted_icon("clear.svg", theme.icon_color, 14))
        self.canvas.set_theme(theme)
        for name, button in self._legend_buttons.items():
            series = self.canvas.series.get(name)
            if series is not None:
                self._apply_legend_dot(button, series)
        apply_window_titlebar_theme(self, theme)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        apply_window_titlebar_theme(self, self._theme)

    @property
    def capturing(self) -> bool:
        return self.isVisible() or self.background.isChecked()

    def capture_boundary(self, reason):
        self.canvas.axis.boundary(reason)

    def start_session(self) -> None:
        if self.keep_history.isChecked():
            self.canvas.axis.boundary("reconnect")
            self._update_status()
        else:
            self.clear()

    def _update_status(self) -> None:
        axis = self.canvas.axis
        mode = axis.active or axis.mode
        device = mode in ("auto", "device")
        self.unit.setEnabled(device and not self._time_field and not self._binary_fields)
        self.wrap.setEnabled(
            device and (self._time_field.gain == 1 if self._time_field else not self._binary_fields)
        )
        name = {
            "auto": "Auto",
            "host": "Host ms",
            "frame": "Frame",
            "device": f"Device {self.unit.currentText()}",
        }[mode]
        msg = [name]
        if axis.segment:
            msg.append(f"Segment {axis.segment + 1} ({axis.reason})")
        if axis.wraps:
            msg.append(f"Wraps {axis.wraps}")
        if axis.skipped:
            msg.append(f"Skipped {axis.skipped}")
        text = " · ".join(msg)
        if self.status.text() != text:
            self.status.setText(text)

    def append_points(self, points: list[PlotPoint], host_ms: float) -> None:
        if not points:
            return
        added = self.canvas.append_points(points, host_ms)
        for name in added:
            self._add_legend_button(name)

    def clear(self) -> None:
        self.pause_button.setChecked(False)
        self.canvas.clear()
        self.channel.clear()
        self._measurement()
        self.canvas.buffer.axis = PlotAxis(self.mode.currentData(), self.wrap.currentData())
        self._update_status()
        for button in self._legend_buttons.values():
            self._legend_layout.removeWidget(button)
            button.deleteLater()
        self._legend_buttons.clear()
        self._legend_scroll.hide()

    def force_close(self) -> None:
        self._allow_close = True
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._allow_close:
            super().closeEvent(event)
            return
        event.ignore()
        self.hide()

    def _on_window_size_changed(self) -> None:
        size = self.window_combo.currentData()
        if isinstance(size, int):
            self.canvas.set_window_size(size)

    def _on_auto_y_toggled(self, checked: bool) -> None:
        self.canvas.set_auto_y(checked)

    def _on_pause_toggled(self, checked: bool) -> None:
        self.canvas.set_paused(checked)
        self.pause_button.setText("Resume" if checked else "Pause")
        self.window_combo.setEnabled(not checked)
        if not checked:
            self.measure_button.setChecked(False)
        self._refresh_legend_values()
        self._measurement()

    def _add_legend_button(self, name: str) -> None:
        series = self.canvas.series[name]
        series.scale = self._scales.get(name, Scale())
        if name in self._binary_fields:
            source = self._binary_fields[name]
            series.scale = replace(series.scale, unit=source.unit, gain=source.gain)
        button = QPushButton(name)
        button.setObjectName("pill")
        button.setCheckable(True)
        button.setChecked(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setIconSize(QSize(10, 10))
        self._apply_legend_dot(button, series)
        button.toggled.connect(
            lambda checked, ch=name: self.canvas.set_channel_visible(ch, checked)
        )
        self._legend_layout.insertWidget(self._legend_layout.count() - 1, button)
        self._legend_buttons[name] = button
        self.channel.addItem(name)
        self._legend_scroll.show()

    def _apply_legend_dot(self, button: QPushButton, series: PlotSeries) -> None:
        from PyQt6.QtGui import QIcon

        button.setIcon(QIcon(_color_dot_icon(self.canvas.color(series))))

    def _refresh_legend_values(self) -> None:
        if not self.isVisible():
            return
        self._update_status()
        for name, button in self._legend_buttons.items():
            series = self.canvas.series.get(name)
            if series is not None:
                value = (
                    format_tick(series.scale.apply(series.samples[-1].raw))
                    if series.samples
                    else "—"
                )
                side = "R" if series.scale.right else "L"
                label = f"{side} · {name}: {value} {series.scale.unit}".rstrip()
                button.setText(label.replace("&", "&&"))
