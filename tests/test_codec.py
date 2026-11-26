import pytest

from serialtool.core.codec import DisplayDecoder, StreamDecoder, encode_payload
from serialtool.core.models import SerialConfig, SerialToolError


@pytest.mark.parametrize("text", ["01 A0 ff", "01A0FF", "01\nA0\tFF"])
def test_hex_accepts_complete_bytes_and_whitespace(text):
    assert encode_payload(text, "hex", "utf-8", "none") == b"\x01\xa0\xff"


@pytest.mark.parametrize("text", ["0", "0x01", "01,FF", "GG", ""])
def test_hex_rejects_invalid_or_empty_input(text):
    with pytest.raises(SerialToolError):
        encode_payload(text, "hex", "utf-8", "none")


def test_text_encoding_and_line_ending():
    assert encode_payload("串口", "text", "gb18030", "crlf") == "串口\r\n".encode("gb18030")
    assert encode_payload("00", "hex", "utf-8", "lf") == b"\x00\n"
    with pytest.raises(SerialToolError, match="ascii"):
        encode_payload("串口", "text", "ascii", "none")


def test_payload_limit():
    with pytest.raises(SerialToolError, match="1 MiB"):
        encode_payload("a" * (1024 * 1024 + 1), "text", "utf-8", "none")


def test_incremental_decoder_preserves_split_unicode():
    decoder = StreamDecoder()
    data = "串口".encode()
    assert decoder.decode(data[:1]) == ""
    assert decoder.decode(data[1:4]) == "串"
    assert decoder.decode(data[4:]) == "口"
    assert decoder.decode(b"", final=True) == ""


def test_incomplete_character_is_visible_at_disconnect():
    decoder = StreamDecoder()
    assert decoder.decode(b"\xe4") == ""
    assert decoder.decode(b"", final=True) == "\ufffd"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"first\r\nsecond\r\n", "first\nsecond\n"),
        (b"first\rsecond\n\nthird", "first\nsecond\n\nthird"),
        ("串口\r\r\n日志".encode(), "串口\n\n日志"),
    ],
)
def test_display_decoder_is_independent_of_read_boundaries(data, expected):
    for split in range(len(data) + 1):
        decoder = DisplayDecoder()
        actual = decoder.decode(data[:split]) + decoder.decode(data[split:], final=True)
        assert actual == expected
    decoder = DisplayDecoder()
    assert "".join(decoder.decode(bytes([byte])) for byte in data) == expected


def test_custom_baudrate_and_invalid_config():
    SerialConfig("COM3", baudrate=250000).validate()
    for config in (
        SerialConfig(""),
        SerialConfig("COM3", baudrate=0),
        SerialConfig("COM3", baudrate=2_147_483_648),
        SerialConfig("COM3", flow_control="invalid"),
    ):
        with pytest.raises(SerialToolError):
            config.validate()
