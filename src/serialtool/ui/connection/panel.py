from PyQt6.QtCore import QSignalBlocker, QSize, Qt
from PyQt6.QtGui import QIntValidator
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from serialtool.core.models import BAUD_RATES, SerialConfig, SerialToolError
from serialtool.ui.common.widgets import (
    ElidedLabel,
    make_combo,
    make_divider,
    make_label,
)


class ConnectionPanel(QFrame):
    def __init__(self, profiles, log_directory):
        super().__init__()
        self.profiles = profiles
        self.setObjectName("sidebar")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        header = QHBoxLayout()
        self.back_button = QPushButton("Monitor")
        header.addWidget(self.back_button)
        self.connection_title = make_label("Connection", "section")
        header.addWidget(self.connection_title)
        header.addStretch()
        self.theme_button = QPushButton("Dark")
        self.theme_button.setObjectName("ghost")
        self.theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_button.setIconSize(QSize(14, 14))
        self.theme_button.setToolTip("Switch between Light and Dark themes")
        header.addWidget(self.theme_button)
        layout.addLayout(header)

        layout.addWidget(self.profiles)
        port_group = QVBoxLayout()
        port_group.setSpacing(5)
        port_group.addWidget(make_label("Port", "fieldLabel"))
        port_row = QHBoxLayout()
        port_row.setSpacing(8)
        self.port_combo = QComboBox()
        self.port_combo.setEditable(False)
        self.port_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.port_combo.setMinimumContentsLength(10)
        self.port_combo.setToolTip("Select an available serial port")
        self.port_combo.setPlaceholderText("Select a port")
        self.port_combo.setMaxVisibleItems(12)
        self.port_combo.currentIndexChanged.connect(self._port_info)
        self.refresh_button = QPushButton()
        self.refresh_button.setAccessibleName("Refresh ports")
        self.refresh_button.setToolTip("Refresh serial ports")
        self.refresh_button.setFixedSize(34, 34)
        self.refresh_button.setStyleSheet("padding: 0;")
        self.refresh_button.setIconSize(QSize(14, 14))
        port_row.addWidget(self.port_combo, 1)
        port_row.addWidget(self.refresh_button)
        port_group.addLayout(port_row)
        layout.addLayout(port_group)

        baud_group = QVBoxLayout()
        baud_group.setSpacing(5)
        baud_group.addWidget(make_label("Baud rate (custom allowed)", "fieldLabel"))
        self.baud_combo = QComboBox()
        self.baud_combo.setEditable(True)
        self.baud_combo.addItems([str(rate) for rate in BAUD_RATES])
        self.baud_combo.setCurrentText("115200")
        self.baud_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.baud_combo.lineEdit().setValidator(QIntValidator(1, 2_147_483_647, self))
        self.baud_combo.setToolTip(
            "Pick a preset or type any positive integer; actual support depends on the driver"
        )
        baud_group.addWidget(self.baud_combo)
        layout.addLayout(baud_group)

        self.data_bits = make_combo([(str(size), str(size)) for size in (8, 7, 6, 5)])
        self.parity = make_combo(
            [
                ("None", "N"),
                ("Even", "E"),
                ("Odd", "O"),
                ("Mark", "M"),
                ("Space", "S"),
            ]
        )
        self.stop_bits = make_combo([("1", "1"), ("1.5", "1.5"), ("2", "2")])
        self.flow_control = make_combo(
            [
                ("None", "none"),
                ("RTS/CTS", "rtscts"),
                ("XON/XOFF", "xonxoff"),
            ]
        )
        params_grid = QGridLayout()
        params_grid.setHorizontalSpacing(10)
        params_grid.setVerticalSpacing(4)
        params_grid.addWidget(make_label("Data bits", "fieldLabel"), 0, 0)
        params_grid.addWidget(make_label("Parity", "fieldLabel"), 0, 1)
        params_grid.addWidget(self.data_bits, 1, 0)
        params_grid.addWidget(self.parity, 1, 1)
        params_grid.setRowMinimumHeight(2, 6)
        params_grid.addWidget(make_label("Stop bits", "fieldLabel"), 3, 0)
        params_grid.addWidget(make_label("Flow control", "fieldLabel"), 3, 1)
        params_grid.addWidget(self.stop_bits, 4, 0)
        params_grid.addWidget(self.flow_control, 4, 1)
        layout.addLayout(params_grid)

        layout.addSpacing(2)
        self.connect_button = QPushButton("Connect")
        self.connect_button.setObjectName("primary")
        self.connect_button.setMinimumHeight(40)
        self.connect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.connect_button)
        self.connection_controls = [
            self.profiles,
            self.port_combo,
            self.baud_combo,
            self.data_bits,
            self.parity,
            self.stop_bits,
            self.flow_control,
            self.refresh_button,
        ]

        layout.addSpacing(12)
        layout.addStretch(1)
        layout.addWidget(make_divider())
        layout.addSpacing(4)

        log_header = QHBoxLayout()
        log_header.addWidget(make_label("Session log", "section"))
        log_header.addStretch()
        self.recording_status = make_label("● Off", "statusPill")
        log_header.addWidget(self.recording_status)
        layout.addLayout(log_header)

        self.recording_checkbox = QCheckBox("Record log")
        self.recording_checkbox.setToolTip(
            "Off by default; can be toggled while connected, old data is not backfilled"
        )
        self.raw_checkbox = QCheckBox("Raw capture")
        self.raw_checkbox.setToolTip("Store exact RX/TX bytes in a separate SQLite file")
        options = QHBoxLayout()
        options.addWidget(self.recording_checkbox)
        options.addWidget(self.raw_checkbox)
        layout.addLayout(options)

        hint = make_label("TXT log and lossless SQLite capture.", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        log_card = QFrame()
        log_card.setObjectName("logCard")
        log_card_layout = QVBoxLayout(log_card)
        log_card_layout.setContentsMargins(10, 8, 10, 8)
        log_card_layout.setSpacing(6)
        self.log_label = ElidedLabel("No log file yet")
        self.log_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        log_card_layout.addWidget(self.log_label)
        self.capture_label = ElidedLabel("")
        self.capture_label.hide()
        log_card_layout.addWidget(self.capture_label)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        self.folder_icon_label = QLabel()
        self.folder_icon_label.setFixedSize(14, 14)
        self.directory_label = ElidedLabel(str(log_directory))
        dir_row.addWidget(self.folder_icon_label)
        dir_row.addWidget(self.directory_label, 1)
        log_card_layout.addLayout(dir_row)
        layout.addWidget(log_card)

        log_buttons = QHBoxLayout()
        log_buttons.setSpacing(10)
        self.choose_directory_button = QPushButton("Choose folder")
        self.open_directory = QPushButton("Open folder")
        log_buttons.addWidget(self.choose_directory_button)
        log_buttons.addWidget(self.open_directory)
        layout.addLayout(log_buttons)

    def _port_info(self) -> None:
        self.port_combo.setToolTip(self.port_combo.currentText() or "Select an available port")

    def selected_port(self) -> str:
        return self.port_combo.currentData() or ""

    def config(self) -> SerialConfig:
        try:
            baudrate = int(self.baud_combo.currentText().strip())
        except ValueError as exc:
            raise SerialToolError("Enter a valid integer baud rate.") from exc
        config = SerialConfig(
            port=self.selected_port(),
            baudrate=baudrate,
            bytesize=int(self.data_bits.currentData()),
            parity=self.parity.currentData(),
            stopbits=float(self.stop_bits.currentData()),
            flow_control=self.flow_control.currentData(),
        )
        config.validate()
        return config

    def show_ports(self, ports):
        current = self.selected_port()
        with QSignalBlocker(self.port_combo):
            self.port_combo.clear()
            for device, description in ports:
                label = f"{device} — {description}"
                self.port_combo.addItem(label, device)
                self.port_combo.setItemData(
                    self.port_combo.count() - 1, label, Qt.ItemDataRole.ToolTipRole
                )
            if current:
                index = self.port_combo.findData(current)
                if index < 0:
                    self.port_combo.addItem(f"{current} — not detected", current)
                    index = self.port_combo.count() - 1
                self.port_combo.setCurrentIndex(index)
        self._port_info()
