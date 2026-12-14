"""Project key isolation. Default keeps legacy unprefixed keys."""

from uuid import uuid4

from PyQt6.QtCore import QSettings

from serialtool.core.models import SerialToolError


class ProjectSettings:
    def __init__(self, store):
        self.store = store
        self.names = {}
        store.beginGroup("projects")
        try:
            for key in store.childGroups():
                name = store.value(f"{key}/name", "", type=str)
                if name:
                    self.names[key] = name
        finally:
            store.endGroup()
        selected = store.value("active_project", "", type=str)
        self.current = selected if selected in self.names else ""

    def select(self, key):
        if key and key not in self.names:
            raise SerialToolError("Unknown project.")
        self.current = key
        self.store.setValue("active_project", key)

    def create(self, name):
        name = name.strip()
        if (
            not name
            or len(name) > 48
            or not name.isprintable()
            or name.casefold() in {s.casefold() for s in ("Default", *self.names.values())}
        ):
            raise SerialToolError("Enter a unique name (1–48 characters).")
        key = uuid4().hex
        self.store.setValue(f"projects/{key}/name", name)
        self.check_saved()
        self.names[key] = name
        return key

    def remove(self, key):
        if key and key != self.current and key in self.names:
            self.store.remove(f"projects/{key}")
            self.check_saved()
            del self.names[key]

    def _key(self, key):
        return f"projects/{self.current}/{key}" if self.current else key

    def value(self, key, default, **kwargs):
        return self.store.value(self._key(key), default, **kwargs)

    def setValue(self, key, value):
        self.store.setValue(self._key(key), value)

    def status(self):
        return self.store.status()

    def sync(self):
        self.store.sync()

    def check_saved(self):
        self.sync()
        if self.status() != QSettings.Status.NoError:
            raise SerialToolError("Cannot save project settings.")
