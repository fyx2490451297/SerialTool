import re

_MONITOR_PREFIX = re.compile(r"^(?:\[\d{2}:\d{2}:\d{2}\.\d{3}\]\s+)?(?:RX|TX)\s+")
_LEVEL = re.compile(
    r"^(?:\[\d[^\]\r\n]{0,63}\]\s*)?"
    r"(?:\[(TRACE|DEBUG|INFO|WARN|WARNING|ERR|ERROR|FATAL|CRITICAL)\]"
    r"|(TRACE|DEBUG|INFO|WARN|WARNING|ERR|ERROR|FATAL|CRITICAL)\b(?=[:\s]|$))",
    re.IGNORECASE,
)
_ALIASES = {"WARN": "WARNING", "ERR": "ERROR", "FATAL": "CRITICAL"}


def detect_log_level(text: str) -> str | None:
    """Read a level from the line header, not severity words in its message."""
    payload = _MONITOR_PREFIX.sub("", text, count=1).lstrip()
    match = _LEVEL.match(payload)
    if match is None:
        return None
    level = (match.group(1) or match.group(2)).upper()
    return _ALIASES.get(level, level)
