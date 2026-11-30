from dataclasses import asdict, dataclass
from enum import StrEnum

BAUD_RATES = (
    1200,
    2400,
    4800,
    9600,
    19200,
    38400,
    57600,
    115200,
    230400,
    460800,
    921600,
    1000000,
    1500000,
    2000000,
)
ENCODINGS = ("utf-8", "gb18030", "ascii", "latin-1")


class SerialToolError(Exception):
    """An operational error that should be reported to the user."""


class ConnectionState(StrEnum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTING = "disconnecting"


@dataclass(frozen=True, slots=True)
class SerialConfig:
    port: str
    baudrate: int = 115200
    bytesize: int = 8
    parity: str = "N"
    stopbits: float = 1
    flow_control: str = "none"

    def validate(self) -> None:
        if not self.port.strip():
            raise SerialToolError("Select a serial port.")
        if not 0 < self.baudrate <= 2_147_483_647:
            raise SerialToolError("Baud rate must be an integer between 1 and 2147483647.")
        if self.bytesize not in (5, 6, 7, 8):
            raise SerialToolError("Unsupported data bits.")
        if self.parity not in ("N", "E", "O", "M", "S"):
            raise SerialToolError("Unsupported parity.")
        if self.stopbits not in (1, 1.5, 2):
            raise SerialToolError("Unsupported stop bits.")
        if self.flow_control not in ("none", "rtscts", "xonxoff"):
            raise SerialToolError("Unsupported flow control setting.")

    def metadata(self) -> dict[str, str | int | float]:
        return asdict(self)
