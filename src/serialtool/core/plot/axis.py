"""Shared plot clock. A segment boundary always breaks every channel's path."""

from dataclasses import dataclass, field

from serialtool.core.plot.parser import PlotPoint

MAX_CHANNELS = 32
MAX_CHANNEL_LENGTH = 64


@dataclass
class PlotAxis:
    mode: str = "auto"
    modulus: int | None = None
    active: str = ""
    segment: int = 0
    wraps: int = 0
    skipped: int = 0
    reason: str = ""
    _last: dict[str, float] = field(default_factory=dict)
    _frame: int | None = None
    _floor: float | None = None
    _origin: float | None = None
    _offset: float = 0
    _end: float | None = None
    _pending: bool = False

    def boundary(self, reason: str) -> None:
        if self._end is not None and not self._pending:
            self.segment += 1
            self._pending = True
            self.reason = reason
            self._last.clear()
            self._origin = None
            self._floor = None

    def coordinate(self, point: PlotPoint, host_ms: float) -> float | None:
        if not self.active:
            if self.mode == "auto":
                self.active = "device" if point.x is not None else "frame"
            else:
                self.active = self.mode
        if self.active == "device":
            if point.x is None or (self.modulus and not 0 <= point.x < self.modulus):
                self.skipped += 1
                return None
            raw = point.x
        else:
            raw = host_ms if self.active == "host" else float(point.frame)

        # Different channels may have slightly different device timestamps.
        # A previously unseen channel can be first after a shared counter wrap.
        last = self._last.get(point.channel)
        if point.frame != self._frame and self._floor is not None:
            last = max(last, self._floor) if last is not None else self._floor
        if last is not None and raw < last:
            if self.active == "device" and self.modulus and last - raw > self.modulus / 2:
                self._offset += self.modulus
                self.wraps += 1
                self._last.clear()
                self._floor = None
            else:
                self.boundary("clock back")
        if self._origin is None:
            self._origin = raw if self.active != "device" else 0
        value = raw - self._origin
        if self._pending and self._end is not None:
            # Stitch segments with a visual gap of one axis unit, never a measured delay.
            self._offset = self._end + 1 - value
            self._pending = False
        x = value + self._offset
        if point.frame != self._frame or self._floor is None:
            self._floor = raw
        else:
            self._floor = min(self._floor, raw)
        self._frame = point.frame
        self._last[point.channel] = raw
        self._end = x if self._end is None else max(self._end, x)
        return x
