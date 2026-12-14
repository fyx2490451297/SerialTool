import math
import struct
from dataclasses import replace

import pytest

from serialtool.core.binary import BinaryParser, Field, Protocol, checksum


@pytest.mark.parametrize(
    ("name", "expected"), [("crc8", 0xF4), ("crc16", 0x4B37), ("crc32", 0xCBF43926)]
)
def test_crc_check_vectors(name, expected):
    assert checksum(name, b"123456789") == expected


def packet(seq=0):
    payload = struct.pack("<BHhH", seq, 1234, -125, 2410)
    body = bytes([len(payload)]) + payload
    return b"\xaa\x55" + body + checksum("crc16", body).to_bytes(2, "little") + b"\r\n"


def test_split_glued_noise_and_raw_mapping():
    data = b"\x00\xaa" + packet(255) + packet(0)
    for n in range(1, len(data) + 1):
        p = BinaryParser(Protocol())
        points = []
        for i in range(0, len(data), n):
            points.extend(p.feed(data[i : i + n]))
        assert [(v.channel, v.value, v.frame) for v in points] == [
            (name, val, frame)
            for frame in (0, 1)
            for name, val in [("rpm", 1234), ("Iq", -125), ("Vbus", 2410)]
        ]
        assert p.latest["Iq"] == -1.25
        assert p.stats.valid == 2 and p.stats.wraps == 1 and p.stats.missing == 0
        assert p.stats.noise == 2
        assert p.pending == 0


def test_invalid_frames_do_not_update_sequence_or_latest():
    p = BinaryParser(Protocol())
    p.feed(packet(254))
    bad = bytearray(packet(255))
    bad[5] ^= 8
    assert p.feed(bad) == []
    assert p.latest["seq"] == 254
    assert p.stats.crc == 1
    assert len(p.feed(packet(1))) == 3
    assert (p.stats.missing, p.stats.wraps, p.stats.gaps) == (2, 1, 1)
    p.feed(packet(1) + packet(0))
    assert p.stats.duplicates == p.stats.backward == 1
    assert p.stats.missing == 2


def test_wrong_length_trailer_truncation_and_recovery():
    p = BinaryParser(replace(Protocol(), max_frame=64))
    assert len(p.feed(b"\xaa\x55\xff" + packet()[:-1] + b"!" + packet(5))) == 3
    assert p.stats.length == p.stats.tail == 1
    assert p.feed(b"\xaa\x55\x30\x11" + packet(6)) == []
    assert len(p.finish()) == 3
    assert p.stats.truncated == 1 and p.pending == 0
    assert not p.feed(packet(7)[:6])
    assert not p.finish()
    assert p.stats.truncated == 2
    assert not p.feed(packet(7)[6:])


def test_fixed_big_endian_and_embedded_header():
    fields = (Field("time", 0, "u16", 0.5, "ms", "time"), Field("a", 2, "f32"))
    cfg = Protocol(
        tail="",
        size=6,
        length_bytes=0,
        order="big",
        crc="crc32",
        crc_order="big",
        coverage="full",
        fields=fields,
    )
    body = bytes.fromhex("AA 55 AA 55 3F 80 00 00")
    frame = body + checksum("crc32", body).to_bytes(4, "big")
    p = BinaryParser(cfg)
    assert not p.feed(frame[:7])
    (point,) = p.feed(frame[7:])
    assert point.x == 0xAA55 * 0.5 and point.value == 1.0


def test_nonfinite_rejected_and_buffer_bounded():
    cfg = Protocol(
        tail="",
        length_bytes=2,
        order="big",
        crc="crc8",
        coverage="payload",
        fields=(Field("data", 0, "f32"),),
    )
    p = BinaryParser(cfg)
    data = struct.pack(">f", math.nan)
    assert not p.feed(b"\xaa\x55\x00\x04" + data + bytes([checksum("crc8", data)]))
    assert p.stats.invalid == 1
    assert not p.feed(b"x" * 100000 + b"\xaa")
    assert p.pending == 1
    assert Protocol.from_json(cfg.to_json()) == cfg


@pytest.mark.parametrize(
    "change",
    [
        dict(header=""),
        dict(header="GG"),
        dict(length_bytes=3),
        dict(max_frame=6),
        dict(size=1, length_bytes=0),
        dict(crc="unknown"),
        dict(fields=()),
        dict(fields=(Field("x", 0, "f32", role="seq"),)),
        dict(fields=(Field("x", 0, "i16"), Field("x", 1, "u16"))),
        dict(fields=(Field("x", 0, "u8", math.inf),)),
    ],
)
def test_bad_schema_rejected(change):
    with pytest.raises(ValueError):
        BinaryParser(replace(Protocol(), **change))


def test_valid_variable_size_big_endian_length_with_padding():
    cfg = Protocol(
        length_bytes=2,
        order="big",
        crc="crc8",
        coverage="payload",
        tail="",
        fields=(Field("temp", 1, "i16", 0.1, "C"), Field("flags", 3, "u8", role="value")),
    )
    p = BinaryParser(cfg)
    for n in (4, 16, 245):
        data = b"\x00\xff\x9c\x01" + bytes(n - 4)
        points = p.feed(b"\xaa\x55" + n.to_bytes(2, "big") + data + bytes([checksum("crc8", data)]))
        assert len(points) == 1 and points[0].value == -100
        assert p.latest == {"temp": -10, "flags": 1}
    assert p.stats.valid == 3 and p.pending == 0


def test_known_demo_crc_and_burst_with_corruption():
    demo = bytes.fromhex("AA 55 07 01 D2 04 83 FF 6A 09 05 8D 0D 0A")
    assert packet(1) == demo
    p = BinaryParser(Protocol())
    data = bytearray()
    for i in range(4096):
        frame = bytearray(packet(i % 256))
        if i % 128 == 63:
            frame[10] ^= 1
        data.extend(frame)
    points = []
    for pos in range(0, len(data), 113):
        points.extend(p.feed(data[pos : pos + 113]))
        assert p.pending < p.protocol.max_frame
    assert p.stats.valid == 4064
    assert p.stats.crc == p.stats.gaps == p.stats.missing == 32
    assert p.stats.wraps == 15 and len(points) == 4064 * 3


def test_short_payload_is_not_decoded_as_part_of_next_frame():
    parser = BinaryParser(Protocol())
    assert parser.feed(b"\xaa\x55\x01\x42" + packet(7))[0].frame == 0
    assert parser.stats.valid == parser.stats.length == 1
    assert parser.latest["seq"] == 7


@pytest.mark.parametrize("raw", ["null", "[]", '{"fields":[{}]}', '{"fields":[]}', "bad JSON"])
def test_malformed_library(raw):
    with pytest.raises(ValueError):
        Protocol.from_json(raw)


def test_incomplete_header_discarded_at_session_boundary():
    parser = BinaryParser(Protocol())
    assert parser.feed(b"\xaa") == []
    assert parser.finish() == [] and parser.pending == 0
    assert parser.feed(packet()[1:]) == []
    assert parser.stats.valid == 0 and parser.stats.truncated == 1
