"""Standalone real-time serial waveform plot window rendered with PyQt6 QPainter."""

from __future__ import annotations

from bisect import bisect_left
from collections import deque
from dataclasses import dataclass, field

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import (
    QCloseEvent,
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from serialtool.core.plot_axis import MAX_CHANNEL_LENGTH, MAX_CHANNELS, PlotAxis
from serialtool.core.plotter import PlotPoint
from serialtool.ui.theme import (
    DEFAULT_THEME,
    Theme,
    apply_window_titlebar_theme,
    get_theme,
    load_tinted_icon,
)

LIGHT_SERIES_COLORS = (
    "#2563eb",
    "#dc2626",
    "#059669",
    "#d97706",
    "#7c3aed",
    "#0891b2",
    "#db2777",
    "#4f46e5",
)

DARK_SERIES_COLORS = (
    "#60a5fa",
    "#f87171",
    "#34d399",
    "#fbbf24",
    "#a78bfa",
    "#22d3ee",
    "#f472b6",
    "#818cf8",
)

WINDOW_SIZE_OPTIONS = (100, 200, 500, 1000, 2000)


@dataclass
class PlotSeries:
    name: str
    color_index: int
    points: deque[tuple[float, float]] = field(default_factory=deque)
    visible: bool = True
    segments: deque[int] = field(default_factory=deque)
    last_value: float = 0.0


def _format_tick(value: float) -> str:
    if value == 0:
        return "0"
    abs_val = abs(value)
    if abs_val >= 10_000 or abs_val < 0.01:
        return f"{value:.2e}"
    return f"{value:.4g}"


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


class PlotCanvas(QWidget):
    """High-FPS anti-aliased multi-channel waveform canvas."""

    def __init__(self, theme: Theme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._series: dict[str, PlotSeries] = {}
        self.axis = PlotAxis()
        self._window_size = 500
        self._auto_y = True
        self._paused = False
        self._locked_y: tuple[float, float] | None = None
        self._hover_pos: QPointF | None = None
        self._dirty = False

        self.setMouseTracking(True)
        self.setMinimumHeight(260)

        self._repaint_timer = QTimer(self)
        self._repaint_timer.setInterval(33)
        self._repaint_timer.timeout.connect(self._flush_repaint)
        self._repaint_timer.start()

    @property
    def series(self) -> dict[str, PlotSeries]:
        return self._series

    def series_color(self, color_index: int) -> str:
        palette = DARK_SERIES_COLORS if self._theme.name == "dark" else LIGHT_SERIES_COLORS
        return palette[color_index % len(palette)]

    def set_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.update()

    def set_window_size(self, size: int) -> None:
        self._window_size = max(10, size)
        for item in self._series.values():
            item.points = deque(item.points, maxlen=self._window_size)
            item.segments = deque(item.segments, maxlen=self._window_size)
        self.update()

    def set_auto_y(self, enabled: bool) -> None:
        self._auto_y = enabled
        if enabled:
            self._locked_y = None
        else:
            self._locked_y = self._compute_y_range()
        self.update()

    def set_paused(self, paused: bool) -> None:
        self._paused = paused

    def set_channel_visible(self, name: str, visible: bool) -> None:
        if name in self._series:
            self._series[name].visible = visible
            self.update()

    def append_points(self, points: list[PlotPoint], host_ms: float) -> list[str]:
        if self._paused or not points:
            return []
        added_channels: list[str] = []
        for point in points:
            series = self._series.get(point.channel)
            if series is None and (
                len(self._series) >= MAX_CHANNELS or len(point.channel) > MAX_CHANNEL_LENGTH
            ):
                self.axis.skipped += 1
                continue
            x_val = self.axis.coordinate(point, host_ms)
            if x_val is None:
                continue
            if series is None:
                series = PlotSeries(
                    name=point.channel,
                    color_index=len(self._series),
                    points=deque(maxlen=self._window_size),
                    segments=deque(maxlen=self._window_size),
                )
                self._series[point.channel] = series
                added_channels.append(point.channel)
            series.segments.append(self.axis.segment)
            series.last_value = point.value
            series.points.append((x_val, point.value))
        self._dirty = True
        return added_channels

    def clear(self) -> None:
        self._series.clear()
        self._locked_y = None
        self._dirty = False
        self.update()

    def _flush_repaint(self) -> None:
        if self._dirty:
            self._dirty = False
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._hover_pos = event.position()
        self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hover_pos = None
        self.update()
        super().leaveEvent(event)

    def _visible_series(self) -> list[PlotSeries]:
        return [s for s in self._series.values() if s.visible and s.points]

    def _compute_x_range(self, visible: list[PlotSeries]) -> tuple[float, float]:
        x_min = min(s.points[0][0] for s in visible)
        x_max = max(s.points[-1][0] for s in visible)
        if x_max <= x_min:
            x_max = x_min + 1.0
        return x_min, x_max

    def _compute_y_range(self) -> tuple[float, float]:
        visible = self._visible_series()
        if not visible:
            return -1.0, 1.0
        y_min = min(y for s in visible for _, y in s.points)
        y_max = max(y for s in visible for _, y in s.points)
        if y_max == y_min:
            pad = max(abs(y_min) * 0.1, 1.0)
            return y_min - pad, y_max + pad
        pad = (y_max - y_min) * 0.08
        return y_min - pad, y_max + pad

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        dark = self._theme.name == "dark"
        bg = QColor("#18202c" if dark else "#ffffff")
        border = QColor("#303b4e" if dark else "#dbe1ea")
        grid = QColor("#273244" if dark else "#edf1f7")
        zero_line = QColor("#475569" if dark else "#cbd5e1")
        axis_fg = QColor("#94a3b8" if dark else "#64748b")
        hint_fg = QColor("#94a3b8" if dark else "#64748b")
        hint_title = QColor("#e2e8f0" if dark else "#334155")

        outer = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(outer, 10, 10)

        visible = self._visible_series()
        if not visible:
            self._paint_empty_state(painter, outer, hint_title, hint_fg)
            painter.end()
            return

        left_pad, right_pad, top_pad, bottom_pad = 64.0, 18.0, 16.0, 30.0
        plot_rect = QRectF(
            left_pad,
            top_pad,
            max(10.0, self.width() - left_pad - right_pad),
            max(10.0, self.height() - top_pad - bottom_pad),
        )

        x_min, x_max = self._compute_x_range(visible)
        if self._auto_y or self._locked_y is None:
            y_min, y_max = self._compute_y_range()
        else:
            y_min, y_max = self._locked_y

        axis_font = QFont("Consolas", 9)
        painter.setFont(axis_font)
        metrics = QFontMetrics(axis_font)

        # Horizontal grid & Y labels
        y_steps = 5
        for i in range(y_steps + 1):
            frac = i / y_steps
            y_val = y_max - frac * (y_max - y_min)
            y_px = plot_rect.top() + frac * plot_rect.height()
            painter.setPen(QPen(grid, 1.0))
            painter.drawLine(QPointF(plot_rect.left(), y_px), QPointF(plot_rect.right(), y_px))
            painter.setPen(axis_fg)
            label = _format_tick(y_val)
            painter.drawText(
                QRectF(4, y_px - metrics.height() / 2, left_pad - 12, metrics.height()),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

        # Vertical grid & X labels
        x_steps = min(5, max(1, int(plot_rect.width() / 126)))
        for i in range(x_steps + 1):
            frac = i / x_steps
            x_val = x_min + frac * (x_max - x_min)
            x_px = plot_rect.left() + frac * plot_rect.width()
            painter.setPen(QPen(grid, 1.0))
            painter.drawLine(QPointF(x_px, plot_rect.top()), QPointF(x_px, plot_rect.bottom()))
            painter.setPen(axis_fg)
            label = f"{x_val:.15g}"
            label_width = metrics.horizontalAdvance(label) + 4
            label_left = max(0.0, min(x_px - label_width / 2, self.width() - label_width))
            painter.drawText(
                QRectF(label_left, plot_rect.bottom() + 6, label_width, 18),
                Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                label,
            )

        # Emphasize zero line when visible
        if y_min < 0.0 < y_max:
            zero_y = plot_rect.bottom() - ((0.0 - y_min) / (y_max - y_min)) * plot_rect.height()
            painter.setPen(QPen(zero_line, 1.1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(plot_rect.left(), zero_y), QPointF(plot_rect.right(), zero_y))

        # Clip to plot region and draw waveforms
        painter.save()
        painter.setClipRect(plot_rect)
        x_span = x_max - x_min
        y_span = y_max - y_min
        for series in visible:
            path = QPainterPath()
            previous = None
            painter.setPen(QPen(QColor(self.series_color(series.color_index)), 2.5))
            for (x_val, y_val), segment in zip(series.points, series.segments, strict=True):
                px = plot_rect.left() + ((x_val - x_min) / x_span) * plot_rect.width()
                py = plot_rect.bottom() - ((y_val - y_min) / y_span) * plot_rect.height()
                if segment != previous:
                    path.moveTo(px, py)
                    painter.drawPoint(QPointF(px, py))
                    previous = segment
                else:
                    path.lineTo(px, py)
            pen = QPen(QColor(self.series_color(series.color_index)), 1.9)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            if len(series.points) == 1:
                x_val, y_val = series.points[0]
                px = plot_rect.left() + ((x_val - x_min) / x_span) * plot_rect.width()
                py = plot_rect.bottom() - ((y_val - y_min) / y_span) * plot_rect.height()
                painter.setBrush(QColor(self.series_color(series.color_index)))
                painter.drawEllipse(QPointF(px, py), 3.0, 3.0)
            else:
                painter.drawPath(path)
        painter.restore()

        # Crosshair & tooltip on hover
        if self._hover_pos is not None and plot_rect.contains(self._hover_pos):
            self._paint_crosshair(painter, plot_rect, visible, x_min, x_max, y_min, y_max, dark)

        painter.end()

    def _paint_empty_state(
        self, painter: QPainter, rect: QRectF, title_color: QColor, body_color: QColor
    ) -> None:
        title_font = QFont("Segoe UI", 12, QFont.Weight.DemiBold)
        body_font = QFont("Consolas", 10)
        center_y = rect.center().y()

        painter.setFont(title_font)
        painter.setPen(title_color)
        painter.drawText(
            QRectF(rect.left(), center_y - 36, rect.width(), 24),
            Qt.AlignmentFlag.AlignCenter,
            "Waiting for plot data...",
        )
        painter.setFont(body_font)
        painter.setPen(body_color)
        painter.drawText(
            QRectF(rect.left(), center_y - 4, rect.width(), 46),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            "Send lines starting with '>' from MCU:\n>ch1:1.2,ch2:3.4    or    >temp:25.6",
        )

    def _paint_crosshair(
        self,
        painter: QPainter,
        plot_rect: QRectF,
        visible: list[PlotSeries],
        x_min: float,
        x_max: float,
        y_min: float,
        y_max: float,
        dark: bool,
    ) -> None:
        assert self._hover_pos is not None
        hx = self._hover_pos.x()
        frac_x = (hx - plot_rect.left()) / plot_rect.width()
        target_x = x_min + frac_x * (x_max - x_min)

        guide = QColor("#64748b" if dark else "#94a3b8")
        painter.setPen(QPen(guide, 1.0, Qt.PenStyle.DotLine))
        painter.drawLine(QPointF(hx, plot_rect.top()), QPointF(hx, plot_rect.bottom()))

        rows: list[tuple[str, str, str]] = []
        x_span = x_max - x_min
        y_span = y_max - y_min
        for series in visible:
            xs = [pt[0] for pt in series.points]
            pos = bisect_left(xs, target_x)
            if pos <= 0:
                nearest = series.points[0]
            elif pos >= len(series.points):
                nearest = series.points[-1]
            else:
                before = series.points[pos - 1]
                after = series.points[pos]
                nearest = before if abs(before[0] - target_x) <= abs(after[0] - target_x) else after
            color = self.series_color(series.color_index)
            px = plot_rect.left() + ((nearest[0] - x_min) / x_span) * plot_rect.width()
            py = plot_rect.bottom() - ((nearest[1] - y_min) / y_span) * plot_rect.height()
            if plot_rect.contains(QPointF(px, py)):
                painter.setPen(QPen(QColor("#ffffff" if dark else "#ffffff"), 1.5))
                painter.setBrush(QColor(color))
                painter.drawEllipse(QPointF(px, py), 3.6, 3.6)
            rows.append((color, series.name, _format_tick(nearest[1])))

        if not rows:
            return
        font = QFont("Consolas", 9)
        painter.setFont(font)
        fm = QFontMetrics(font)
        header = f"x = {target_x:.15g}"
        line_h = fm.height() + 3
        max_w = max(
            fm.horizontalAdvance(header),
            *(fm.horizontalAdvance(f"  {name}: {val}") + 12 for _, name, val in rows),
        )
        box_w = max_w + 20
        box_h = (len(rows) + 1) * line_h + 14
        bx = hx + 14 if hx + 14 + box_w < plot_rect.right() else hx - 14 - box_w
        by = plot_rect.top() + 8
        box = QRectF(bx, by, box_w, box_h)

        painter.setPen(QPen(QColor("#3c4b62" if dark else "#cbd5e1"), 1.0))
        painter.setBrush(QColor(24, 32, 44, 232) if dark else QColor(255, 255, 255, 238))
        painter.drawRoundedRect(box, 8, 8)

        painter.setPen(QColor("#94a3b8" if dark else "#64748b"))
        painter.drawText(QPointF(bx + 10, by + 7 + fm.ascent()), header)
        for idx, (color, name, val) in enumerate(rows, start=1):
            y_base = by + 7 + idx * line_h
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QRectF(bx + 10, y_base + 3, 7, 7))
            painter.setPen(QColor("#e2e8f0" if dark else "#1e293b"))
            painter.drawText(QPointF(bx + 22, y_base + fm.ascent()), f"{name}: {val}")


class PlotWindow(QWidget):
    """Independent, resizable real-time waveform viewer."""

    def __init__(self, theme: Theme | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self._theme = theme or get_theme(DEFAULT_THEME)
        self._allow_close = False
        self._legend_buttons: dict[str, QPushButton] = {}

        self.setWindowTitle("SerialTool · Plot")
        self.resize(860, 520)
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
        self._legend_scroll.setFixedHeight(36)
        self._legend_scroll.setWidget(self._legend_container)
        self._legend_scroll.hide()
        layout.addWidget(self._legend_scroll)

        self.canvas = PlotCanvas(self._theme, self)
        layout.addWidget(self.canvas, 1)

        self._legend_timer = QTimer(self)
        self._legend_timer.setInterval(120)
        self._legend_timer.timeout.connect(self._refresh_legend_values)
        self._legend_timer.start()

        self.apply_theme(self._theme)
        self._update_status()

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        self.setStyleSheet(theme.stylesheet)
        self.clear_button.setIcon(load_tinted_icon("clear.svg", theme.icon_color, 14))
        self.canvas.set_theme(theme)
        for name, button in self._legend_buttons.items():
            series = self.canvas.series.get(name)
            if series is not None:
                self._apply_legend_dot(button, series.color_index)
        apply_window_titlebar_theme(self, theme)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        apply_window_titlebar_theme(self, self._theme)

    @property
    def capturing(self) -> bool:
        return self.isVisible() or self.background.isChecked()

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
        self.unit.setEnabled(device)
        self.wrap.setEnabled(device)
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
        self.canvas.clear()
        self.canvas.axis = PlotAxis(self.mode.currentData(), self.wrap.currentData())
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

    def _add_legend_button(self, name: str) -> None:
        series = self.canvas.series[name]
        button = QPushButton(f"{name}: {_format_tick(series.last_value)}")
        button.setObjectName("pill")
        button.setCheckable(True)
        button.setChecked(True)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setIconSize(QSize(10, 10))
        self._apply_legend_dot(button, series.color_index)
        button.toggled.connect(
            lambda checked, ch=name: self.canvas.set_channel_visible(ch, checked)
        )
        self._legend_layout.insertWidget(self._legend_layout.count() - 1, button)
        self._legend_buttons[name] = button
        self._legend_scroll.show()

    def _apply_legend_dot(self, button: QPushButton, color_index: int) -> None:
        from PyQt6.QtGui import QIcon

        button.setIcon(QIcon(_color_dot_icon(self.canvas.series_color(color_index))))

    def _refresh_legend_values(self) -> None:
        if not self.isVisible():
            return
        self._update_status()
        for name, button in self._legend_buttons.items():
            series = self.canvas.series.get(name)
            if series is not None:
                button.setText(f"{name}: {_format_tick(series.last_value)}")
