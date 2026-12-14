"""Project-specific library with validated reads and writes."""

from serialtool.core.commands import Command, dump_commands, load_commands

EXAMPLES = [
    Command("Device version", "Examples", "GET VERSION", "text", "crlf", False),
    Command("Device status", "Examples", "GET STATUS", "text", "crlf", False),
    Command("Read parameter", "Examples", "GET ${key}", "text", "lf", False),
]


class CommandRepository:
    def __init__(self, settings):
        self.settings = settings

    def load(self):
        defaults = [] if self.settings.current else EXAMPLES
        raw = self.settings.value("commands", dump_commands(defaults), type=str)
        return load_commands(raw)

    def save(self, commands):
        raw = dump_commands(commands)
        checked = load_commands(raw)
        self.settings.setValue("commands", raw)
        self.settings.check_saved()
        return checked
