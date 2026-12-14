"""Pure-Python parser for Teleplot-style serial plot lines (>ch1:1.2,ch2:3.4)."""

from __future__ import annotations

import math
from dataclasses import dataclass

from serialtool.core.codec import DisplayDecoder

MAX_PLOT_LINE_LENGTH = 16_384


@dataclass(frozen=True)
class PlotPoint:
    channel: str
    value: float
    x: float | None = None
    frame: int = 0


def _parse_finite_float(raw: str) -> float | None:
    text = raw.strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _strip_teleplot_meta(raw: str) -> str:
    text = raw.split("|", 1)[0]
    text = text.split("§", 1)[0]
    return text.strip()


def parse_plot_line(line: str, frame: int = 0) -> list[PlotPoint]:
    """Parse a single decoded line into plot points.

    Supported formats (leading '>' required):
      - >ch1:1.2,ch2:3.4
      - >temp:25.6
      - >temp:1700000:25.6
      - >temp:25.6§C|g
      - >1.2,3.4,5.6
    """
    stripped = line.strip()
    if not stripped.startswith(">"):
        return []
    body = stripped[1:].strip()
    if not body:
        return []

    points: list[PlotPoint] = []
    unnamed_index = 1
    for part in body.split(","):
        token = _strip_teleplot_meta(part)
        if not token:
            continue
        if ":" in token:
            pieces = [piece.strip() for piece in token.split(":")]
            if len(pieces) == 2:
                name, raw_val = pieces
                val = _parse_finite_float(raw_val)
                if name and val is not None:
                    points.append(PlotPoint(channel=name, value=val, frame=frame))
            elif len(pieces) == 3:
                name, raw_x, raw_val = pieces
                x_val = _parse_finite_float(raw_x)
                val = _parse_finite_float(raw_val)
                if name and x_val is not None and val is not None:
                    points.append(PlotPoint(channel=name, value=val, x=x_val, frame=frame))
        else:
            val = _parse_finite_float(token)
            if val is not None:
                points.append(PlotPoint(channel=f"ch{unnamed_index}", value=val, frame=frame))
                unnamed_index += 1
    return points


class PlotStreamParser:
    """Incrementally decodes serial RX chunks and emits PlotPoints per complete line."""

    def __init__(self, encoding: str = "utf-8", max_line_length: int = MAX_PLOT_LINE_LENGTH):
        self._frame = 0
        self._encoding = encoding
        self._max_line_length = max_line_length
        self._decoder = DisplayDecoder(encoding)
        self._buffer = ""
        self._discarding = False

    def reset(self, encoding: str | None = None, *, keep_frame: bool = False) -> None:
        if not keep_frame:
            self._frame = 0
        if encoding is not None:
            self._encoding = encoding
        self._decoder = DisplayDecoder(self._encoding)
        self._buffer = ""
        self._discarding = False

    def _parse_frame(self, line: str) -> list[PlotPoint]:
        points = parse_plot_line(line, self._frame)
        if points:
            self._frame += 1
        return points

    def feed(self, data: bytes) -> list[PlotPoint]:
        if not data:
            return []
        return self._consume_text(self._decoder.decode(data))

    def flush(self) -> list[PlotPoint]:
        points = self._consume_text(self._decoder.decode(b"", final=True))
        if self._buffer and not self._discarding:
            points.extend(self._parse_frame(self._buffer))
        self._buffer = ""
        self._discarding = False
        return points

    def _consume_text(self, text: str) -> list[PlotPoint]:
        if not text:
            return []
        points: list[PlotPoint] = []
        fragments = text.split("\n")
        for index, fragment in enumerate(fragments):
            is_last = index == len(fragments) - 1
            if self._discarding:
                if not is_last:
                    self._discarding = False
                    self._buffer = ""
                continue
            if not is_last:
                if len(self._buffer) + len(fragment) <= self._max_line_length:
                    points.extend(self._parse_frame(self._buffer + fragment))
                self._buffer = ""
            else:
                if len(self._buffer) + len(fragment) > self._max_line_length:
                    self._buffer = ""
                    self._discarding = True
                else:
                    self._buffer += fragment
        return points
