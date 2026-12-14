"""Standalone real-time serial waveform plot window rendered with PyQt6 QPainter."""

from __future__ import annotations

import json
import math
from bisect import bisect_left
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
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
from serialtool.core.plot_analysis import Sample, Scale, Snapshot, measure, viewport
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
    live: deque[Sample] = field(default_factory=deque)
    visible: bool = True
    frozen: tuple[Sample, ...] | None = None
    scale: Scale = field(default_factory=Scale)

    @property
    def samples(self):
        return self.live if self.frozen is None else self.frozen

    @property
    def last_value(self):
        return self.samples[-1].raw

    @property
    def points(self):
        return [(sample.x, sample.raw) for sample in self.samples]

    @property
    def segments(self):
        return [sample.segment for sample in self.samples]

    def nearest(self, x: float) -> Sample:
        samples = self.samples
        i = bisect_left(samples, x, key=lambda s: s.x)
        if i == len(samples) or (i and x - samples[i - 1].x <= samples[i].x - x):
            i -= 1
        return samples[i]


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

    freeze_requested = pyqtSignal()
    live_requested = pyqtSignal()
    selection_changed = pyqtSignal()

    def __init__(self, theme: Theme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._series: dict[str, PlotSeries] = {}
        self.axis = PlotAxis()
        self._window_size = 500
        self._auto_y = True
        self._paused = False
        self._locked_y = {}
        self.plot_rect = QRectF()
        self.view = None
        self.cursors: list[float] = []
        self.measuring = False
        self.channel = ""
        self._drag = None
        self._drag_cursor = None
        self._hover_pos: QPointF | None = None
        self._dirty = False

        self.setMouseTracking(True)
        self.setMinimumHeight(185)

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
            item.live = deque(item.live, maxlen=self._window_size)
        self.update()

    def set_auto_y(self, enabled: bool) -> None:
        self._auto_y = enabled
        self._locked_y.clear()
        self.update()

    def set_paused(self, paused: bool) -> None:
        if paused == self._paused:
            return
        self._paused = paused
        self.unsetCursor()
        for series in self._series.values():
            series.frozen = tuple(series.live) if paused else None
        self.view = None
        self._drag = self._drag_cursor = None
        self.cursors.clear()
        self.update()

    def reset_selection(self):
        self.cursors.clear()
        self._drag_cursor = None
        self.selection_changed.emit()
        self.update()

    def color(self, series):
        return series.scale.color or self.series_color(series.color_index)

    def set_channel_visible(self, name: str, visible: bool) -> None:
        if name in self._series:
            self._series[name].visible = visible
            if self.view is not None:
                self.view = viewport(self.bounds(), *self.view)
            self.update()

    def append_points(self, points: list[PlotPoint], host_ms: float) -> list[str]:
        if not points:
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
                    live=deque(maxlen=self._window_size),
                    frozen=() if self._paused else None,
                )
                self._series[point.channel] = series
                added_channels.append(point.channel)
            series.live.append(
                Sample(point.frame, self.axis.segment, x_val, point.value, host_ms, point.x)
            )
        if not self._paused:
            self._dirty = True
        return added_channels

    def clear(self) -> None:
        self._series.clear()
        self._locked_y.clear()
        self.view = None
        self.cursors.clear()
        self.plot_rect = QRectF()
        self._dirty = False
        self.update()

    def _flush_repaint(self) -> None:
        if self._dirty:
            self._dirty = False
            self.update()

    def bounds(self):
        visible = self._visible_series()
        return self._compute_x_range(visible) if visible else (0.0, 1.0)

    def x_at(self, px):
        start, end = self.view or self.bounds()
        fraction = (px - self.plot_rect.left()) / max(1, self.plot_rect.width())
        return start + max(0, min(1, fraction)) * (end - start)

    def wheelEvent(self, event):
        if not self.plot_rect.contains(event.position()) or not event.angleDelta().y():
            return
        self.freeze_requested.emit()
        start, end = self.view or self.bounds()
        x = self.x_at(event.position().x())
        factor = 0.8 if event.angleDelta().y() > 0 else 1.25
        self.view = viewport(self.bounds(), x + (start - x) * factor, x + (end - x) * factor)
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.live_requested.emit()

    def _snap(self, px):
        series = self._series.get(self.channel)
        if series is None or not series.samples:
            return
        self.cursors[self._drag_cursor] = series.nearest(self.x_at(px)).x
        self.selection_changed.emit()
        self.update()

    def mousePressEvent(self, event):
        if not self.plot_rect.contains(event.position()) or not self._visible_series():
            return
        px = event.position().x()
        if self.measuring and event.button() == Qt.MouseButton.LeftButton:
            series = self._series.get(self.channel)
            if not series or not series.samples:
                return
            if len(self.cursors) < 2:
                self._drag_cursor = len(self.cursors)
                self.cursors.append(0.0)
            else:
                self._drag_cursor = min(
                    range(2), key=lambda i: abs(self.cursors[i] - self.x_at(px))
                )
            self._snap(px)
        elif event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self.freeze_requested.emit()
            self._drag = (px, self.view or self.bounds())
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, event):
        self._drag = self._drag_cursor = None
        self.unsetCursor()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._hover_pos = event.position()
        if self._drag_cursor is not None:
            self._snap(event.position().x())
        elif self._drag:
            px, (start, end) = self._drag
            shift = (px - event.position().x()) * (end - start) / max(1, self.plot_rect.width())
            self.view = viewport(self.bounds(), start + shift, end + shift)
        self.update()

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hover_pos = None
        self.update()
        super().leaveEvent(event)

    def _visible_series(self) -> list[PlotSeries]:
        return [s for s in self._series.values() if s.visible and s.samples]

    def _compute_x_range(self, visible: list[PlotSeries]) -> tuple[float, float]:
        x_min = min(s.samples[0].x for s in visible)
        x_max = max(s.samples[-1].x for s in visible)
        if x_max <= x_min:
            x_max = x_min + max(1.0, math.ulp(x_min))
        return x_min, x_max

    def _y_range(self, right: bool):
        if not self._auto_y and right in self._locked_y:
            return self._locked_y[right]
        values = [
            s.scale.apply(p.raw)
            for s in self._visible_series()
            if s.scale.right == right
            for p in s.samples
            if not self.view or self.view[0] <= p.x <= self.view[1]
        ]
        if not values:
            values = [
                s.scale.apply(p.raw)
                for s in self._visible_series()
                if s.scale.right == right
                for p in s.samples
            ]
        if not values:
            return -1.0, 1.0
        lo, hi = min(values), max(values)
        pad = (hi - lo) * 0.08 if hi != lo else max(abs(lo) * 0.1, 1)
        result = (lo - pad, hi + pad)
        if not self._auto_y:
            self._locked_y[right] = result
        return result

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
            self.plot_rect = QRectF()
            self._paint_empty_state(painter, outer, hint_title, hint_fg)
            painter.end()
            return

        sides = {s.scale.right for s in visible}
        left_pad = 78 if False in sides else 20
        right_pad = 78 if True in sides else 20
        self.plot_rect = plot_rect = QRectF(
            left_pad, 30, self.width() - left_pad - right_pad, self.height() - 64
        )
        x_min, x_max = self.view or self._compute_x_range(visible)
        ranges = {right: self._y_range(right) for right in sides}
        axis_font = QFont("Consolas", 9)
        painter.setFont(axis_font)
        metrics = QFontMetrics(axis_font)
        for i in range(6):
            frac = i / 5
            y_px = plot_rect.top() + frac * plot_rect.height()
            painter.setPen(QPen(grid, 1.0))
            painter.drawLine(QPointF(plot_rect.left(), y_px), QPointF(plot_rect.right(), y_px))
        for right, (y_min, y_max) in ranges.items():
            group = [s for s in visible if s.scale.right == right]
            units = list(dict.fromkeys(s.scale.unit for s in group if s.scale.unit))
            title = ("R" if right else "L") + (" · " + "/".join(units) if units else "")
            painter.setPen(QColor(self.color(group[0])))
            align = Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft
            painter.drawText(
                QRectF(9, 3, self.width() - 18, 20),
                align,
                metrics.elidedText(title, Qt.TextElideMode.ElideRight, self.width() // 2 - 15),
            )
            painter.setPen(axis_fg)
            for i in range(6):
                frac = i / 5
                y_px = plot_rect.top() + frac * plot_rect.height()
                x = plot_rect.right() + 8 if right else 3
                painter.drawText(
                    QRectF(x, y_px - 10, 67, 20),
                    (Qt.AlignmentFlag.AlignLeft if right else Qt.AlignmentFlag.AlignRight)
                    | Qt.AlignmentFlag.AlignVCenter,
                    _format_tick(y_max - frac * (y_max - y_min)),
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
        y_min, y_max = ranges[False] if False in sides else ranges[True]
        if y_min < 0.0 < y_max:
            zero_y = plot_rect.bottom() - ((0.0 - y_min) / (y_max - y_min)) * plot_rect.height()
            painter.setPen(QPen(zero_line, 1.1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(plot_rect.left(), zero_y), QPointF(plot_rect.right(), zero_y))

        # Clip to plot region and draw waveforms
        painter.save()
        painter.setClipRect(plot_rect)
        x_span = x_max - x_min
        for series in visible:
            y_min, y_max = ranges[series.scale.right]
            path = QPainterPath()
            previous = None
            color = QColor(self.color(series))
            painter.setPen(QPen(color, 3.0))
            for sample in series.samples:
                px = plot_rect.left() + (sample.x - x_min) / x_span * plot_rect.width()
                value = series.scale.apply(sample.raw)
                py = plot_rect.bottom() - (value - y_min) / (y_max - y_min) * plot_rect.height()
                if sample.segment != previous:
                    path.moveTo(px, py)
                    painter.drawPoint(QPointF(px, py))
                    previous = sample.segment
                else:
                    path.lineTo(px, py)
            pen = QPen(color, 1.9)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        positions = [
            plot_rect.left() + (x - x_min) / x_span * plot_rect.width() for x in self.cursors
        ]
        if len(positions) == 2:
            painter.fillRect(
                QRectF(
                    min(positions),
                    plot_rect.top(),
                    abs(positions[1] - positions[0]),
                    plot_rect.height(),
                ),
                QColor(64, 135, 240, 26),
            )
        for idx, px in enumerate(positions):
            painter.setPen(QPen(QColor("#d97706" if idx else "#0d9488"), 1.5))
            painter.drawLine(QPointF(px, plot_rect.top()), QPointF(px, plot_rect.bottom()))
            painter.drawText(
                QPointF(px + 4 if px < plot_rect.right() - 16 else px - 13, plot_rect.top() + 15),
                "AB"[idx],
            )
        painter.restore()
        if (
            self._hover_pos is not None
            and plot_rect.contains(self._hover_pos)
            and not self.measuring
            and not self._drag
        ):
            self._paint_crosshair(painter, plot_rect, visible, x_min, x_max, ranges, dark)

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
        ranges: dict[bool, tuple[float, float]],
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
        for series in visible:
            nearest = series.nearest(target_x)
            color = self.color(series)
            y_min, y_max = ranges[series.scale.right]
            value = series.scale.apply(nearest.raw)
            px = plot_rect.left() + ((nearest.x - x_min) / x_span) * plot_rect.width()
            py = plot_rect.bottom() - ((value - y_min) / (y_max - y_min)) * plot_rect.height()
            if plot_rect.contains(QPointF(px, py)):
                painter.setPen(QPen(QColor("#ffffff" if dark else "#ffffff"), 1.5))
                painter.setBrush(QColor(color))
                painter.drawEllipse(QPointF(px, py), 3.6, 3.6)
            rows.append((color, series.name, f"{_format_tick(value)} {series.scale.unit}"))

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
                    _format_tick(series.scale.apply(series.samples[-1].raw))
                    if series.samples
                    else "—"
                )
                side = "R" if series.scale.right else "L"
                label = f"{side} · {name}: {value} {series.scale.unit}".rstrip()
                button.setText(label.replace("&", "&&"))
