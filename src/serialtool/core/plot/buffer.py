"""Bounded waveform history and immutable paused samples."""

from __future__ import annotations

from bisect import bisect_left
from collections import deque
from dataclasses import dataclass, field

from serialtool.core.plot.analysis import Sample, Scale
from serialtool.core.plot.axis import MAX_CHANNEL_LENGTH, MAX_CHANNELS, PlotAxis
from serialtool.core.plot.parser import PlotPoint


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


class PlotBuffer:
    def __init__(self):
        self.series: dict[str, PlotSeries] = {}
        self.axis = PlotAxis()
        self._window_size = 500
        self._paused = False

    def resize(self, size):
        self._window_size = max(10, size)
        for item in self.series.values():
            item.live = deque(item.live, maxlen=self._window_size)

    def set_paused(self, paused):
        self._paused = paused
        for series in self.series.values():
            series.frozen = tuple(series.live) if paused else None

    def append_points(self, points: list[PlotPoint], host_ms: float) -> list[str]:
        if not points:
            return []
        added_channels: list[str] = []
        for point in points:
            series = self.series.get(point.channel)
            if series is None and (
                len(self.series) >= MAX_CHANNELS or len(point.channel) > MAX_CHANNEL_LENGTH
            ):
                self.axis.skipped += 1
                continue
            x_val = self.axis.coordinate(point, host_ms)
            if x_val is None:
                continue
            if series is None:
                series = PlotSeries(
                    name=point.channel,
                    color_index=len(self.series),
                    live=deque(maxlen=self._window_size),
                    frozen=() if self._paused else None,
                )
                self.series[point.channel] = series
                added_channels.append(point.channel)
            series.live.append(
                Sample(point.frame, self.axis.segment, x_val, point.value, host_ms, point.x)
            )
        return added_channels
