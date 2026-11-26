import codecs
import re

from serialtool.core.models import SerialToolError

LINE_ENDINGS = {"none": b"", "lf": b"\n", "crlf": b"\r\n", "cr": b"\r"}


def encode_payload(text: str, mode: str, encoding: str, line_ending: str) -> bytes:
    if line_ending not in LINE_ENDINGS:
        raise SerialToolError("不支持的行结束符。")
    if mode == "hex":
        compact = re.sub(r"\s+", "", text)
        if len(compact) % 2 or re.fullmatch(r"[0-9a-fA-F]*", compact) is None:
            raise SerialToolError("HEX 必须是完整字节，例如：01 A0 FF；不接受 0x 前缀。")
        payload = bytes.fromhex(compact)
    elif mode == "text":
        try:
            payload = text.encode(encoding, errors="strict")
        except (UnicodeError, LookupError) as exc:
            raise SerialToolError(f"文本不能使用 {encoding} 编码：{exc}") from exc
    else:
        raise SerialToolError("不支持的发送模式。")
    if not payload:
        raise SerialToolError("发送内容不能为空。")
    if len(payload) > 1024 * 1024:
        raise SerialToolError("单次发送不能超过 1 MiB，请分批发送。")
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
