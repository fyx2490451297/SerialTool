"""Waveform measurements and export, independent of Qt and serial I/O."""

import csv
import math
import os
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Sample:
    frame: int
    segment: int
    x: float
    raw: float
    host_ms: float
    device: float | None


@dataclass(frozen=True, slots=True)
class Scale:
    unit: str = ""
    gain: float = 1.0
    offset: float = 0.0
    right: bool = False
    color: str = ""

    def apply(self, raw: float) -> float:
        return raw * self.gain + self.offset


@dataclass(frozen=True, slots=True)
class Statistics:
    count: int
    low: float
    high: float
    mean: float
    rms: float

    @property
    def peak(self) -> float:
        return self.high - self.low


def measure(samples: Iterable[Sample], scale: Scale, a: float, b: float) -> Statistics | None:
    start, end = sorted((a, b))
    values = [scale.apply(s.raw) for s in samples if start <= s.x <= end]
    if not values or not all(map(math.isfinite, values)):
        return None
    n = len(values)
    # Normalize before squaring to avoid overflowing on large finite readings.
    factor = max(map(abs, values)) or 1.0
    rms = math.sqrt(math.fsum((v / factor) ** 2 for v in values) / n) * factor
    try:
        mean = math.fsum(values) / n
    except OverflowError:
        mean = (math.fsum(v / factor for v in values) / n) * factor
    return Statistics(n, min(values), max(values), mean, rms)


def viewport(bounds: tuple[float, float], start: float, end: float) -> tuple[float, float]:
    low, high = bounds
    span = min(high - low, max(end - start, (high - low) * 1e-6, math.ulp(low), math.ulp(high)))
    start = min(max(low, start), high - span)
    return start, start + span


Snapshot = dict[str, tuple[Scale, Sequence[Sample]]]


def write_csv(path: Path, basis: str, unit: str, snapshot: Snapshot) -> None:
    """Align on segment, original frame and occurrence, not on rounded timestamps."""
    header = ["segment", "frame", "basis", "x_unit", "host_ms"]
    rows = {}
    for name, (scale, samples) in snapshot.items():
        suffix = f" [{scale.unit}]" if scale.unit else ""
        header.extend([f"x:{name}", f"device:{name}", f"raw:{name}", f"display:{name}{suffix}"])
        counts = {}
        for sample in samples:
            key = (sample.segment, sample.frame)
            index = counts.get(key, 0)
            counts[key] = index + 1
            rows.setdefault((*key, index), {})[name] = sample

    stream = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8-sig", newline="", dir=path.parent, delete=False
    )
    try:
        with stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            for (segment, frame, _), row in sorted(rows.items()):
                values = [segment + 1, frame, basis, unit, next(iter(row.values())).host_ms]
                for name, (scale, _) in snapshot.items():
                    if name not in row:
                        values.extend([""] * 4)
                    else:
                        s = row[name]
                        values.extend([s.x, s.device, s.raw, f"{scale.apply(s.raw):.17g}"])
                writer.writerow(values)
        os.replace(stream.name, path)
    finally:
        Path(stream.name).unlink(missing_ok=True)
