import pytest

from serialtool.core.commands import Command, dump_commands, load_commands, render
from serialtool.core.models import SerialToolError


def test_round_trip_and_parameters():
    command = Command("读取", "Group", "GET ${key} ${key}", "text", "crlf", True)
    assert load_commands(dump_commands([command])) == [command]
    assert render(command.body, {"key": "ADC"}) == "GET ADC ADC"
    assert render('{"value":1}', {}) == '{"value":1}'
    with pytest.raises(SerialToolError):
        render(command.body, {})


@pytest.mark.parametrize(
    "raw",
    [
        "bad json",
        "{}",
        "[null]",
        '[{"name":"X"}]',
        '[{"name":"X","group":"g","body":"AB","mode":"hex","ending":"bad","confirm":true}]',
        '[{"name":"X","group":"g","body":"AB","mode":"hex","ending":"lf","confirm":"false"}]',
        '[{"name":"X","group":"g","body":"GG","mode":"hex","ending":"lf","confirm":false}]',
    ],
)
def test_invalid_commands_rejected(raw):
    with pytest.raises(SerialToolError):
        load_commands(raw)


def test_duplicate_keys_and_hex_parameters():
    command = Command("set", "IO", "AB ${value}", "hex", "none", False)
    assert load_commands(dump_commands([command])) == [command]
    with pytest.raises(SerialToolError):
        load_commands(dump_commands([command, command]))
