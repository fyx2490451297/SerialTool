import os

import pytest
import serial
from fake_serial import FakeSerial

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def serial_port(monkeypatch):
    port = FakeSerial()

    def open_port(*args, **kwargs):
        port.is_open = True
        return port

    monkeypatch.setattr(serial, "Serial", open_port)
    return port
