"""Serializable command templates. Parameters are plain text, never expressions."""

import json
import re
from dataclasses import asdict, dataclass

from serialtool.core.codec import LINE_ENDINGS, encode_payload
from serialtool.core.models import SerialToolError

PARAM = re.compile(r"\$\{([a-zA-Z_][a-zA-Z_0-9]*)\}")
MAX_LIBRARY_BYTES = 1024 * 1024


@dataclass(frozen=True)
class Command:
    name: str
    group: str
    body: str
    mode: str
    ending: str
    confirm: bool

    @property
    def key(self):
        return self.group, self.name

    @property
    def parameters(self):
        return list(dict.fromkeys(PARAM.findall(self.body)))


def render(body: str, values: dict[str, str]) -> str:
    try:
        return PARAM.sub(lambda match: values[match[1]], body)
    except KeyError as exc:
        raise SerialToolError(f"Missing parameter: {exc.args[0]}") from exc


def dump_commands(commands: list[Command]) -> str:
    return json.dumps([asdict(c) for c in commands], ensure_ascii=False, indent=2)


def load_commands(raw: str) -> list[Command]:
    try:
        if len(raw.encode()) > MAX_LIBRARY_BYTES:
            raise ValueError
        items = json.loads(raw)
        if not isinstance(items, list) or len(items) > 256:
            raise ValueError
        result = []
        keys = set()
        for item in items:
            cmd = Command(**item)
            if not all(isinstance(v, str) for v in (*cmd.key, cmd.body, cmd.mode, cmd.ending)):
                raise ValueError
            if any(not v.strip() or len(v) > 64 or not v.isprintable() for v in cmd.key):
                raise ValueError
            if type(cmd.confirm) is not bool or cmd.key in keys or cmd.ending not in LINE_ENDINGS:
                raise ValueError
            if len(cmd.parameters) > 16 or "\x00" in cmd.body:
                raise ValueError
            cmd.body.encode()
            if cmd.mode == "hex" and cmd.parameters:
                if re.fullmatch(r"[a-fA-F0-9\s]*", PARAM.sub("", cmd.body)) is None:
                    raise ValueError
            else:
                encode_payload(cmd.body, cmd.mode, "utf-8", cmd.ending)
            result.append(cmd)
            keys.add(cmd.key)
        return result
    except (TypeError, ValueError, RecursionError) as exc:
        raise SerialToolError(
            "Invalid command library. Check names, duplicate group/name pairs, "
            "data format and limits (256 commands, 16 parameters each, 1 MiB total)."
        ) from exc
