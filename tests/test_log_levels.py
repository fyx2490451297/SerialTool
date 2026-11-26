import pytest

from serialtool.core.log_levels import detect_log_level


@pytest.mark.parametrize(
    ("text", "level"),
    [
        ("[08:53:00.123] RX  [90011] [WARN] temperature high", "WARNING"),
        ("RX  [warning] low battery", "WARNING"),
        ("RX  Warning: low battery", "WARNING"),
        ("TX  [ERROR] command failed", "ERROR"),
        ("RX  [ERR] failed", "ERROR"),
        ("RX  [FATAL] stopped", "CRITICAL"),
        ("RX  [critical] stopped", "CRITICAL"),
        ("RX  [90011] [INFO] an error word in the message", "INFO"),
        ("RX  [DEBUG] warning mentioned here", "DEBUG"),
        ("RX  [TRACE] tick", "TRACE"),
        ("ERR  serial disconnected", "ERROR"),
        ("RX  ordinary error message without a level", None),
        ("RX  [WARN", None),
        ("RX  [ERROR_CODE] value", None),
        ("RX  WARNING_THRESHOLD=30", None),
    ],
)
def test_level_is_recognized_only_in_header(text, level):
    assert detect_log_level(text) == level
