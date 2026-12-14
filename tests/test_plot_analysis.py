import csv
import math

import pytest

from serialtool.core.plot.analysis import Sample, Scale, measure, viewport, write_csv


def sample(frame, value, segment=0):
    return Sample(frame, segment, float(frame), value, 1000 + frame, None)


def test_stats_use_inclusive_selection_and_calibrated_values():
    data = [sample(i, v) for i, v in enumerate([99, -2, 0, 2, 99])]
    result = measure(data, Scale(gain=2, offset=1), 3, 1)
    assert result.count == 3
    assert (result.low, result.high, result.mean, result.peak) == (-3, 5, 1, 8)
    assert result.rms == pytest.approx(math.sqrt(35 / 3))
    assert data[1].raw == -2
    assert measure(data, Scale(), 10, 11) is None


def test_view_clamps_pan_and_preserves_zoom_anchor():
    assert viewport((0, 100), 10, 60) == (10, 60)
    assert viewport((0, 100), -10, 40) == (0, 50)
    assert viewport((0, 100), 80, 120) == (60, 100)
    assert viewport((0, 100), -10, 110) == (0, 100)


def test_csv_aligns_sparse_frames_and_keeps_original_clock(tmp_path):
    path = tmp_path / "plot.csv"
    data = {
        "rpm": (Scale(unit="rpm"), [sample(0, 1000), sample(2, 1100)]),
        "iq": (Scale(unit="A", gain=2), [sample(0, 1), sample(1, 2), sample(2, 3)]),
    }
    write_csv(path, "frame", "frame", data)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["frame"] for row in rows] == ["0", "1", "2"]
    assert [row["raw:rpm"] for row in rows] == ["1000", "", "1100"]
    assert rows[2]["display:iq [A]"] == "6"
    assert rows[2]["raw:iq"] == "3"
    assert rows[2]["basis"] == "frame"


def test_csv_preserves_duplicates_segments_and_raw_device_time(tmp_path):
    data = [
        Sample(0, 0, 9999, 1, 42, 9999),
        Sample(0, 0, 9999, 2, 42, 9999),
        Sample(0, 1, 10000, 3, 43, 0),
    ]
    path = tmp_path / "device.csv"
    write_csv(path, "device", "ms", {"a": (Scale(), data)})
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [row["raw:a"] for row in rows] == ["1", "2", "3"]
    assert rows[-1]["device:a"] == "0"
    assert rows[-1]["x:a"] == "10000"
    assert rows[-1]["segment"] == "2"


def test_statistics_large_and_single_reading():
    s = measure([sample(5, 1e200)], Scale(), 5, 5)
    assert s.rms == s.mean == 1e200 and s.peak == 0
    assert measure([sample(5, 1e200)], Scale(gain=1e200), 5, 5) is None


def test_export_failure_keeps_existing_file(tmp_path, monkeypatch):
    path = tmp_path / "old.csv"
    path.write_text("original", encoding="utf8")

    def locked(*args):
        raise PermissionError("in use")

    monkeypatch.setattr("serialtool.core.plot.analysis.os.replace", locked)
    with pytest.raises(PermissionError):
        write_csv(path, "frame", "frame", {"x": (Scale(), [sample(0, 1)])})
    assert path.read_text(encoding="utf8") == "original"
    assert list(tmp_path.iterdir()) == [path]
