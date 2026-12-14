"""Only activate a new project after a successful save of a disconnected session."""

from serialtool.core.models import ConnectionState


class ProjectController:
    def __init__(self, settings, service):
        self.settings = settings
        self.service = service

    def switch(self, key, save):
        if key == self.settings.current or self.service.state != ConnectionState.DISCONNECTED:
            return False
        save()
        self.settings.select(key)
        return True
