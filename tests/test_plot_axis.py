import pytest

from serialtool.core.plot.axis import PlotAxis
from serialtool.core.plot.parser import PlotPoint


def test_rollback_stitches_new_segment_and_duplicates_keep_position():
    axis = PlotAxis()
    samples = [9998, 9999, 0, 0, 1]
    xs = [axis.coordinate(PlotPoint("rpm", 1, t, i), 0) for i, t in enumerate(samples)]
    assert xs == [9998, 9999, 10000, 10000, 10001]
    assert axis.segment == 1
    assert axis.wraps == 0


@pytest.mark.parametrize("bits", [8, 16, 24, 32])
def test_wrap_is_shared_by_all_channels(bits):
    modulus = 1 << bits
    axis = PlotAxis("device", modulus)
    for channel in ("a", "b"):
        assert axis.coordinate(PlotPoint(channel, 1, modulus - 1), 0) == modulus - 1
    for channel in ("c", "a", "b"):
        assert axis.coordinate(PlotPoint(channel, 1, 0, 1), 0) == modulus
    assert axis.wraps == 1
    assert axis.segment == 0


def test_device_skips_missing_or_invalid_time_and_small_backstep_is_not_wrap():
    axis = PlotAxis("device", 256)
    for t in (None, -1, 256):
        assert axis.coordinate(PlotPoint("a", 2, t), 0) is None
    assert axis.skipped == 3
    assert axis.coordinate(PlotPoint("a", 2, 12), 0) == 12
    assert axis.coordinate(PlotPoint("a", 2, 9), 0) == 13
    assert axis.segment == 1
    assert axis.wraps == 0


def test_host_and_frame_ignore_device_clock_and_keep_session_boundaries():
    host = PlotAxis("host")
    frame = PlotAxis("frame")
    for i, (stamp, expected) in enumerate([(1200, 0), (1200, 0), (1300, 100)]):
        point = PlotPoint("a", 2, 9000 - i, i)
        assert host.coordinate(point, stamp) == expected
        assert frame.coordinate(point, stamp) == i
    host.boundary("reconnect")
    assert host.coordinate(PlotPoint("a", 1), 50) == 101
    assert host.segment == 1
    assert frame.segment == 0


def test_auto_locks_one_basis_even_with_mixed_input():
    axis = PlotAxis()
    assert axis.coordinate(PlotPoint("a", 1), 0) == 0
    assert axis.coordinate(PlotPoint("b", 2, 1234, 1), 0) == 1
    assert axis.active == "frame"
