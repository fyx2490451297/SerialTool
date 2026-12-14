"""Validated UART frame schema and streaming RX parser. No IO or Qt dependencies."""

import json
import math
import struct
import zlib
from dataclasses import asdict, dataclass

from serialtool.core.plot.parser import PlotPoint

TYPES = {
    "u8": "B",
    "i8": "b",
    "u16": "H",
    "i16": "h",
    "u32": "I",
    "i32": "i",
    "f32": "f",
    "f64": "d",
}
ROLES = ("plot", "value", "seq", "time")
CRC_BYTES = {"crc8": 1, "crc16": 2, "crc32": 4}
COVERAGE = ("payload", "body", "full")


def _crc_entry(value: int, reflected: bool) -> int:
    for _ in range(8):
        if reflected:
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
        else:
            value = ((value << 1) & 255) ^ (0x07 if value & 0x80 else 0)
    return value


_CRC8 = tuple(_crc_entry(i, False) for i in range(256))
_CRC16 = tuple(_crc_entry(i, True) for i in range(256))


def checksum(kind: str, data: bytes) -> int:
    if kind == "crc32":  # CRC-32/ISO-HDLC
        return zlib.crc32(data)
    if kind == "crc16":  # CRC-16/MODBUS
        crc = 0xFFFF
        for byte in data:
            crc = (crc >> 8) ^ _CRC16[(crc ^ byte) & 255]
        return crc
    if kind == "crc8":  # CRC-8/SMBUS
        crc = 0
        for byte in data:
            crc = _CRC8[crc ^ byte]
        return crc
    raise ValueError("Unknown CRC")


@dataclass(frozen=True)
class Field:
    name: str
    offset: int
    kind: str
    gain: float = 1
    unit: str = ""
    role: str = "plot"


@dataclass(frozen=True)
class Protocol:
    header: str = "AA 55"
    tail: str = "0D 0A"
    length_bytes: int = 1
    size: int = 7
    max_frame: int = 256
    order: str = "little"
    crc: str = "crc16"
    crc_order: str = "little"
    coverage: str = "body"
    idle_ms: int = 1000
    fields: tuple[Field, ...] = (
        Field("seq", 0, "u8", role="seq"),
        Field("rpm", 1, "u16", 1, "rpm"),
        Field("Iq", 3, "i16", 0.01, "A"),
        Field("Vbus", 5, "u16", 0.01, "V"),
    )

    def __post_init__(self):
        if not isinstance(self.header, str) or not isinstance(self.tail, str):
            raise ValueError("Header and tail must be HEX strings.")
        head, tail = bytes.fromhex(self.header), bytes.fromhex(self.tail)
        if not 1 <= len(head) <= 32 or len(tail) > 32:
            raise ValueError("Use a 1–32 byte header and a 0–32 byte tail.")
        if any(
            type(v) is not int for v in (self.length_bytes, self.size, self.max_frame, self.idle_ms)
        ):
            raise ValueError("Lengths and idle timeout must be integers.")
        if self.length_bytes not in (0, 1, 2) or not 1 <= self.max_frame <= 65536:
            raise ValueError("Use fixed length, u8 or u16. Maximum frame size is 65536.")
        if not 0 <= self.idle_ms <= 60000 or not 1 <= self.size <= 65536:
            raise ValueError("Check idle timeout (0–60000 ms) and fixed payload size.")
        if any(v not in ("little", "big") for v in (self.order, self.crc_order)):
            raise ValueError("Unsupported byte order.")
        if self.crc not in CRC_BYTES or self.coverage not in COVERAGE:
            raise ValueError("Check CRC and coverage.")
        overhead = len(head) + len(tail) + self.length_bytes + CRC_BYTES[self.crc]
        limit = self.max_frame - overhead
        if self.length_bytes:
            limit = min(limit, (1 << (8 * self.length_bytes)) - 1)
        else:
            if self.size > limit:
                raise ValueError("Fixed frame exceeds the maximum including header, CRC and tail.")
            limit = self.size
        if not 1 <= len(self.fields) <= 32:
            raise ValueError("Define 1–32 fields.")
        names = set()
        roles = set()
        for field in self.fields:
            if (
                not isinstance(field.name, str)
                or not field.name.strip()
                or len(field.name) > 64
                or not field.name.isprintable()
                or field.name in names
            ):
                raise ValueError("Use unique, non-empty field names up to 64 characters.")
            names.add(field.name)
            if field.kind not in TYPES or field.role not in ROLES:
                raise ValueError(f"{field.name}: unknown type or role.")
            if (
                type(field.offset) is not int
                or field.offset < 0
                or field.offset + struct.calcsize(TYPES[field.kind]) > limit
            ):
                raise ValueError(f"{field.name}: field is outside the payload.")
            if type(field.gain) not in (float, int) or not math.isfinite(field.gain):
                raise ValueError(f"{field.name}: invalid gain.")
            if (
                not isinstance(field.unit, str)
                or len(field.unit) > 16
                or not field.unit.isprintable()
            ):
                raise ValueError(f"{field.name}: use a unit of at most 16 characters.")
            if field.role in ("seq", "time") and field.role in roles:
                raise ValueError("Only one sequence and one time field are allowed.")
            if field.role == "seq" and (not field.kind.startswith("u") or field.gain != 1):
                raise ValueError("Sequence must be unsigned with gain 1.")
            if field.role == "time" and (
                field.gain <= 0 or field.unit not in ("", "ticks", "µs", "ms", "s")
            ):
                raise ValueError("Time needs positive gain and unit ticks, µs, ms or s.")
            roles.add(field.role)

    def to_json(self):
        return json.dumps(asdict(self), indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str):
        try:
            data = json.loads(text)
            data["fields"] = tuple(Field(**f) for f in data["fields"])
            return cls(**data)
        except (KeyError, TypeError, OverflowError, RecursionError) as exc:
            raise ValueError("Invalid protocol schema.") from exc


@dataclass
class Stats:
    valid: int = 0
    crc: int = 0
    length: int = 0
    tail: int = 0
    truncated: int = 0
    invalid: int = 0
    noise: int = 0
    gaps: int = 0
    missing: int = 0
    wraps: int = 0
    backward: int = 0
    duplicates: int = 0


class BinaryParser:
    def __init__(self, protocol: Protocol):
        self.protocol = protocol
        self.stats = Stats()
        self.latest = {}
        self.raw = {}
        self._previous = None
        self._buffer = bytearray()
        self._head = bytes.fromhex(protocol.header)
        self._tail = bytes.fromhex(protocol.tail)
        self._prefix = len(self._head) + protocol.length_bytes
        self._suffix = CRC_BYTES[protocol.crc] + len(self._tail)
        self._crc_start = {"full": 0, "body": len(self._head), "payload": self._prefix}[
            protocol.coverage
        ]
        endian = "<" if protocol.order == "little" else ">"
        self._formats = [(f, struct.Struct(endian + TYPES[f.kind])) for f in protocol.fields]
        self._minimum = max(f.offset + fmt.size for f, fmt in self._formats)

    @property
    def pending(self):
        return len(self._buffer)

    def feed(self, data: bytes) -> list[PlotPoint]:
        self._buffer.extend(data)
        return self._parse(False)

    def finish(self) -> list[PlotPoint]:
        """Drain at idle/disconnect, including frames behind an incomplete candidate."""
        return self._parse(True)

    def _parse(self, final):
        buf = self._buffer
        cfg = self.protocol
        out = []
        pos = 0
        while pos < len(buf):
            start = buf.find(self._head, pos)
            if start < 0:
                keep = min(len(buf) - pos, len(self._head) - 1)
                while keep and not buf.endswith(self._head[:keep]):
                    keep -= 1
                self.stats.noise += len(buf) - pos - keep
                if final and keep:
                    self.stats.truncated += 1
                    keep = 0
                pos = len(buf) - keep
                break
            self.stats.noise += start - pos
            pos = start
            payload = start + self._prefix
            if payload <= len(buf):
                size = (
                    int.from_bytes(buf[start + len(self._head) : payload], cfg.order)
                    if cfg.length_bytes
                    else cfg.size
                )
                end = payload + size
                stop = end + self._suffix
                if size < self._minimum or stop - start > cfg.max_frame:
                    self.stats.length += 1
                    pos += 1
                    continue
                if stop <= len(buf):
                    tail = stop - len(self._tail)
                    if buf[tail:stop] != self._tail:
                        self.stats.tail += 1
                    elif int.from_bytes(buf[end:tail], cfg.crc_order) != checksum(
                        cfg.crc, buf[start + self._crc_start : end]
                    ):
                        self.stats.crc += 1
                    else:
                        self._decode(buf, payload, out)
                        pos = stop
                        continue
                    pos += 1
                    continue
            # Never abandon a plausible split frame merely because its payload contains a header.
            if not final:
                break
            self.stats.truncated += 1
            pos += 1
        del buf[:pos]
        return out

    def _decode(self, buf, start, out):
        values = {}
        raw_values = {}
        plotted = []
        tick = seq = None
        for f, fmt in self._formats:
            raw = fmt.unpack_from(buf, start + f.offset)[0]
            scaled = raw * float(f.gain)
            if not math.isfinite(scaled):
                self.stats.invalid += 1
                return
            raw_values[f.name] = raw
            values[f.name] = scaled
            if f.role == "seq":
                seq = (raw, 1 << (8 * fmt.size))
            elif f.role == "time":
                tick = scaled
            elif f.role == "plot":
                plotted.append((f.name, raw))
        if seq is not None:
            self._sequence(*seq)
        self.raw = raw_values
        self.latest = values
        out.extend(PlotPoint(name, value, tick, self.stats.valid) for name, value in plotted)
        self.stats.valid += 1

    def _sequence(self, seq, modulus):
        last = self._previous
        self._previous = seq
        if last is None:
            return
        diff = (seq - last) % modulus
        if diff == 0:
            self.stats.duplicates += 1
        elif diff >= modulus // 2:
            self.stats.backward += 1
        else:
            if seq < last:
                self.stats.wraps += 1
            if diff > 1:
                self.stats.gaps += 1
                self.stats.missing += diff - 1
