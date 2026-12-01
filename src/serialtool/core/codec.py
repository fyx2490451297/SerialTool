import codecs
import re

from serialtool.core.models import SerialToolError

LINE_ENDINGS = {"none": b"", "lf": b"\n", "crlf": b"\r\n", "cr": b"\r"}


def visible_controls(text: str) -> str:
    return "".join(
        character if character in "\n\t" or ord(character) >= 32 else f"\\x{ord(character):02X}"
        for character in text
    )


def encode_payload(text: str, mode: str, encoding: str, line_ending: str) -> bytes:
    if line_ending not in LINE_ENDINGS:
        raise SerialToolError("Unsupported line ending.")
    if mode == "hex":
        compact = re.sub(r"\s+", "", text)
        if len(compact) % 2 or re.fullmatch(r"[0-9a-fA-F]*", compact) is None:
            raise SerialToolError(
                "HEX must be whole bytes, e.g. 01 A0 FF; the 0x prefix is not accepted."
            )
        payload = bytes.fromhex(compact)
    elif mode == "text":
        try:
            payload = text.encode(encoding, errors="strict")
        except (UnicodeError, LookupError) as exc:
            raise SerialToolError(f"Text cannot be encoded as {encoding}: {exc}") from exc
    else:
        raise SerialToolError("Unsupported send mode.")
    if not payload:
        raise SerialToolError("Payload cannot be empty.")
    if len(payload) > 1024 * 1024:
        raise SerialToolError("A single send cannot exceed 1 MiB; send in smaller batches.")
    return payload + LINE_ENDINGS[line_ending]


class StreamDecoder:
    """Keep multibyte characters intact across serial read boundaries."""

    def __init__(self, encoding: str = "utf-8") -> None:
        self.reset(encoding)

    def reset(self, encoding: str) -> None:
        self._decoder = codecs.getincrementaldecoder(encoding)(errors="replace")

    def decode(self, data: bytes, *, final: bool = False) -> str:
        return self._decoder.decode(data, final=final)


class DisplayDecoder(StreamDecoder):
    """Normalize CR, LF, and split CRLF without buffering incomplete lines."""

    def reset(self, encoding: str) -> None:
        super().reset(encoding)
        self._after_cr = False

    def decode(self, data: bytes, *, final: bool = False) -> str:
        text = super().decode(data, final=final)
        output = []
        for character in text:
            if character == "\n" and self._after_cr:
                self._after_cr = False
                continue
            self._after_cr = character == "\r"
            output.append("\n" if self._after_cr else character)
        return "".join(output)
