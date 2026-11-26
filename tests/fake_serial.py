from queue import Empty, Queue


class FakeSerial:
    """Test-only serial stub with independently injected receive data."""

    def __init__(self, *args, timeout=0.05, **kwargs):
        self.timeout = timeout
        self.is_open = True
        self.received = Queue()
        self.transmitted = bytearray()

    @property
    def in_waiting(self):
        return self.received.qsize()

    def feed(self, data):
        for byte in data:
            self.received.put(byte)

    def read(self, size):
        data = bytearray()
        try:
            data.append(self.received.get(timeout=self.timeout))
        except Empty:
            return b""
        while len(data) < size:
            try:
                data.append(self.received.get_nowait())
            except Empty:
                break
        return bytes(data)

    def write(self, data):
        self.transmitted.extend(data)
        return len(data)

    def close(self):
        self.is_open = False
