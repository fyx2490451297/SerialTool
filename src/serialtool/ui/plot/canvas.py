"""Waveform data series, viewport interaction and painting."""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import deque
from dataclasses import dataclass, field

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt6.QtWidgets import (
    QWidget,
)

from serialtool.core.plot.analysis import Sample, Scale, viewport
from serialtool.core.plot.axis import MAX_CHANNEL_LENGTH, MAX_CHANNELS, PlotAxis
from serialtool.core.plot.parser import PlotPoint
from serialtool.ui.common.theme import (
    Theme,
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


def format_tick(value: float) -> str:
    if value == 0:
        return "0"
    abs_val = abs(value)
    if abs_val >= 10_000 or abs_val < 0.01:
        return f"{value:.2e}"
    return f"{value:.4g}"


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
                    format_tick(y_max - frac * (y_max - y_min)),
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
            rows.append((color, series.name, f"{format_tick(value)} {series.scale.unit}"))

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
