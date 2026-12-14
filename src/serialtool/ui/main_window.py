import asyncio
import logging
import time
from collections.abc import Coroutine
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QSettings, QSignalBlocker, QSize, QStandardPaths, Qt, QTimer, QUrl
from PyQt6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QIntValidator,
    QKeySequence,
    QResizeEvent,
    QTextCharFormat,
    QTextCursor,
)
from PyQt6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from serialtool.core.codec import DisplayDecoder, encode_payload, visible_controls
from serialtool.core.commands import Command
from serialtool.core.models import (
    BAUD_RATES,
    ENCODINGS,
    ConnectionState,
    SerialConfig,
    SerialToolError,
)
from serialtool.core.plot_analysis import Snapshot, write_csv
from serialtool.core.plotter import PlotStreamParser
from serialtool.services.journal import timestamp
from serialtool.services.serial_service import SerialService
from serialtool.ui.command_bar import CommandBar
from serialtool.ui.log_highlighter import LogHighlighter
from serialtool.ui.log_inspector import LogInspector
from serialtool.ui.plot_window import PlotWindow
from serialtool.ui.profiles import Profiles
from serialtool.ui.protocol_window import ProtocolWindow
from serialtool.ui.theme import (
    DEFAULT_THEME,
    Theme,
    apply_window_titlebar_theme,
    get_theme,
    load_tinted_icon,
)

logger = logging.getLogger(__name__)


def make_label(text: str, name: str = "") -> QLabel:
    label = QLabel(text)
    if name:
        label.setObjectName(name)
    return label


def make_combo(items: list[tuple[str, str]]) -> QComboBox:
    combo = QComboBox()
    for label, value in items:
        combo.addItem(label, value)
    return combo


def make_pill(text: str, checked: bool = False, tooltip: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("pill")
    button.setCheckable(True)
    button.setChecked(checked)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if tooltip:
        button.setToolTip(tooltip)
    return button


def make_divider(vertical: bool = False) -> QFrame:
    line = QFrame()
    line.setObjectName("vdivider" if vertical else "divider")
    if vertical:
        line.setFixedHeight(20)
    return line


class ElidedLabel(QLabel):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.setObjectName("muted")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:
        self._full_text = text
        self.setToolTip(text)
        self._update_text()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_text()

    def _update_text(self) -> None:
        super().setText(
            self.fontMetrics().elidedText(
                self._full_text, Qt.TextElideMode.ElideMiddle, self.contentsRect().width()
            )
        )


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self.setWindowTitle("SerialTool")
        self.resize(1220, 820)
        self.setMinimumSize(630, 510)
        self._watch_screen = False
        self._narrow_sidebar = False
        self._wide_sidebar = True
        self._scanning = False
        self._ports = None
        self._connected_at = None
        self._session = 0
        self._sending = False
        self._repeat_job: tuple[Command, bytes] | None = None
        self._repeat_timer = QTimer(self)
        self._repeat_timer.setSingleShot(True)
        self._repeat_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._repeat_timer.timeout.connect(self._repeat_tick)
        self._theme: Theme = get_theme(DEFAULT_THEME)
        self.finished = asyncio.Event()
        self._closing = False
        self._recording_pending = False
        self._capture_pending = False
        self._tasks: set[asyncio.Task[None]] = set()
        self._rx_bytes = 0
        self._tx_bytes = 0
        self._last_rx = 0
        self._settings = settings if settings is not None else QSettings("SerialTool", "SerialTool")
        data_directory = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppLocalDataLocation
        )
        self.default_log_directory = Path(data_directory) / "logs"
        self.log_directory = self.default_log_directory
        self._log_path: Path | None = None
        self._decoders = {"RX": DisplayDecoder(), "TX": DisplayDecoder()}
        self._plot_parser = PlotStreamParser()
        self._plot_gap = False
        self._last_host_ms = 0.0
        self._pending_text: list[str] = []
        self._pending_size = 0
        self._pending_color = ""
        self._pending_start = False
        self._display_timer = QTimer(self)
        self._display_timer.setSingleShot(True)
        self._display_timer.setInterval(25)
        self._display_timer.timeout.connect(self._flush_display)
        self._active_text_direction: str | None = None
        self.service = SerialService(self)
        self.plot_window = PlotWindow(self._theme, self)
        self.plot_window.export_requested.connect(lambda *args: self._spawn(self._write_csv(*args)))
        self.protocol = ProtocolWindow(self)
        self.protocol.applied.connect(self._apply_protocol)
        self.protocol.recovered.connect(self._append_recovered)
        self.profiles = Profiles(self._settings)
        self.profiles.requested.connect(self._switch_project)
        self._build_ui()
        self._defaults = {k: c.currentData() for k, c in self._persisted_combos().items()}
        self._check_defaults = {k: c.isChecked() for k, c in self._persisted_checks().items()}
        self._restore_settings()
        self._apply_theme(self._theme.name)
        self.service.state_changed.connect(self._on_state_changed)
        self.service.data_received.connect(self._on_data)
        self.service.rx_backlog.connect(
            lambda size: self._append_system(f"RX backlog: {size:,} bytes waiting in driver")
        )
        self.service.error_occurred.connect(self._on_service_error)
        self.service.journal_started.connect(self._on_journal_started)
        self.service.capture_changed.connect(self._capture_changed)
        self.service.recording_changed.connect(lambda _: self._update_recording_ui())
        self._on_state_changed(ConnectionState.DISCONNECTED)
        self._rate_timer = QTimer(self)
        self._rate_timer.timeout.connect(self._update_rate)
        self._rate_timer.start(1000)
        self._scan_timer = QTimer(self)
        self._scan_timer.timeout.connect(lambda: self._spawn(self._refresh_ports(auto=True)))
        self._scan_timer.start(2000)
        QTimer.singleShot(0, lambda: self._spawn(self._refresh_ports()))

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        sidebar = self._build_sidebar()
        self.sidebar = QScrollArea()
        self.sidebar.setWidgetResizable(True)
        self.sidebar.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar.setFixedWidth(306)
        self.sidebar.setWidget(sidebar)
        layout.addWidget(self.sidebar)
        self.monitor = self._build_monitor()
        self.monitor.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.monitor, 1)
        self.setCentralWidget(root)
        self.statusBar().setSizeGripEnabled(True)
        self.duration = make_label("", "muted")
        self.statusBar().addPermanentWidget(self.duration)
        self.badge = make_label("", "badge")
        self.statusBar().addPermanentWidget(self.badge)
        self.statusBar().showMessage("Ready · select a port, then connect")

        shortcut = QAction("Send", self)
        shortcut.setShortcut(QKeySequence("Ctrl+Return"))
        shortcut.triggered.connect(self._request_send)
        self.addAction(shortcut)
        stop = QAction("Stop repeat", self)
        stop.setShortcut(QKeySequence("Esc"))
        stop.triggered.connect(self._stop_repeat)
        self.addAction(stop)
        self.stop_repeat = QPushButton("Stop repeat · Esc")
        self.stop_repeat.setObjectName("danger")
        self.stop_repeat.clicked.connect(self._stop_repeat)
        self.statusBar().addPermanentWidget(self.stop_repeat)
        self.stop_repeat.hide()

    def _build_sidebar(self) -> QFrame:
        card = QFrame()
        card.setObjectName("sidebar")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        header = QHBoxLayout()
        self.back_button = QPushButton("Monitor")
        self.back_button.clicked.connect(self._toggle_sidebar)
        header.addWidget(self.back_button)
        self.connection_title = make_label("Connection", "section")
        header.addWidget(self.connection_title)
        header.addStretch()
        self.theme_button = QPushButton("Dark")
        self.theme_button.setObjectName("ghost")
        self.theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.theme_button.setIconSize(QSize(14, 14))
        self.theme_button.setToolTip("Switch between Light and Dark themes")
        self.theme_button.clicked.connect(self._toggle_theme)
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
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setIconSize(QSize(14, 14))
        self.refresh_button.clicked.connect(lambda: self._spawn(self._refresh_ports()))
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
        self.connect_button.clicked.connect(lambda: self._spawn(self._toggle_connection()))
        layout.addWidget(self.connect_button)
        self._connection_controls = [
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
        self.recording_checkbox.toggled.connect(self._request_recording)
        self.raw_checkbox = QCheckBox("Raw capture")
        self.raw_checkbox.setToolTip("Store exact RX/TX bytes in a separate SQLite file")
        self.raw_checkbox.toggled.connect(self._request_capture)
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
        self._folder_icon_label = QLabel()
        self._folder_icon_label.setFixedSize(14, 14)
        self.directory_label = ElidedLabel(str(self.log_directory))
        dir_row.addWidget(self._folder_icon_label)
        dir_row.addWidget(self.directory_label, 1)
        log_card_layout.addLayout(dir_row)
        layout.addWidget(log_card)

        log_buttons = QHBoxLayout()
        log_buttons.setSpacing(10)
        self.choose_directory_button = QPushButton("Choose folder")
        self.choose_directory_button.clicked.connect(self._choose_log_directory)
        open_directory = QPushButton("Open folder")
        open_directory.clicked.connect(lambda: self._spawn(self._open_log_directory()))
        log_buttons.addWidget(self.choose_directory_button)
        log_buttons.addWidget(open_directory)
        layout.addLayout(log_buttons)
        return card

    def _build_monitor(self) -> QFrame:
        card = QFrame()
        card.setObjectName("monitor")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(12)

        top = QHBoxLayout()
        self.sidebar_button = make_pill("Connection", True)
        self.sidebar_button.clicked.connect(self._toggle_sidebar)
        top.addWidget(self.sidebar_button)
        self.monitor_title = make_label("Serial monitor", "section")
        top.addWidget(self.monitor_title)
        self.find_button = QPushButton("Find")
        self.find_button.setToolTip("Search and filter monitor lines (Ctrl+F)")
        top.addWidget(self.find_button)
        self.protocol_button = make_pill("Protocol")
        self.protocol_button.clicked.connect(self._open_protocol)
        top.addWidget(self.protocol_button)
        top.addStretch()
        self.rx_label = make_label("RX  0 B", "metric")
        self.tx_label = make_label("TX  0 B", "metric")
        self.rate_label = make_label("0 B/s", "muted")
        top.addWidget(self.rx_label)
        top.addSpacing(16)
        top.addWidget(self.tx_label)
        top.addSpacing(16)
        top.addWidget(self.rate_label)
        layout.addLayout(top)

        self.toolbar = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        toolbar = QHBoxLayout()
        self.toolbar.addLayout(toolbar)
        toolbar.setSpacing(8)
        self.display_mode = make_combo([("Text", "text"), ("HEX", "hex")])
        self.display_mode.setFixedWidth(78)
        self.display_mode.setToolTip(
            "Display format for RX and TX echo; TXT logs always contain decoded text"
        )
        self.display_mode.currentIndexChanged.connect(self._reset_decoders)
        self.encoding_combo = QComboBox()
        self.encoding_combo.setFixedWidth(98)
        self.encoding_combo.addItems(list(ENCODINGS))
        self.encoding_combo.setToolTip("Encoding for text RX, TX and logs")
        self.encoding_combo.currentTextChanged.connect(self._encoding_changed)

        self.timestamps = make_pill("Timestamps", checked=True)
        self.autoscroll = make_pill("Auto-scroll", checked=True)
        self.wrap = make_pill("Wrap", checked=True)
        self.wrap.toggled.connect(self._set_wrap)
        self.pause = make_pill(
            "Pause",
            checked=False,
            tooltip="Screen output is not buffered while paused; active logging is unaffected",
        )
        self.pause.toggled.connect(self._pause_changed)

        toolbar.addWidget(self.display_mode)
        toolbar.addWidget(self.encoding_combo)
        toolbar.addSpacing(4)
        toolbar.addWidget(make_divider(vertical=True))
        toolbar.addSpacing(4)
        for widget in (self.timestamps, self.autoscroll, self.wrap, self.pause):
            toolbar.addWidget(widget)
        toolbar.addStretch()

        self.plot_button = QPushButton("Plot")
        self.plot_button.setIconSize(QSize(14, 14))
        self.plot_button.setToolTip(
            "Open real-time waveform plot window (parses lines like >ch1:1.2,ch2:3.4)"
        )
        self.plot_button.clicked.connect(self._open_plot_window)
        self.clear_button = QPushButton("Clear")
        self.clear_button.setIconSize(QSize(14, 14))
        self.clear_button.clicked.connect(self._clear_terminal)
        self.export_button = QPushButton("Export")
        self.export_button.setIconSize(QSize(14, 14))
        self.export_button.setToolTip(
            "Export the current view as TXT; session logging is controlled by Record log"
        )
        self.export_button.clicked.connect(self._export_view)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(self.plot_button)
        actions.addWidget(self.clear_button)
        actions.addWidget(self.export_button)
        self.toolbar.addLayout(actions)
        layout.addLayout(self.toolbar)

        self.terminal = QPlainTextEdit()
        self.terminal.setObjectName("terminal")
        self.terminal.setReadOnly(True)
        self.terminal.setMaximumBlockCount(10000)
        self.terminal.setUndoRedoEnabled(False)
        self._log_highlighter = LogHighlighter(
            self.terminal.document(), self._theme.log_level_colors
        )
        self.terminal.setPlaceholderText(
            "Waiting for a serial connection...\n\n"
            '1. Select a port and baud rate, then click "Connect"\n'
            "2. Type below and press Ctrl+Enter to send\n"
            '3. To save logs, tick "Record log" on the left\n\n'
            "No device? Check the driver, USB cable and Device Manager, then refresh."
        )
        layout.addWidget(self.terminal, 1)
        self.inspector = LogInspector(self)
        self.find_button.clicked.connect(self._find_logs)
        for key, callback in (("Ctrl+F", self._find_logs), ("Ctrl+B", self._bookmark_line)):
            action = QAction(self)
            action.setShortcut(QKeySequence(key))
            action.triggered.connect(callback)
            self.addAction(action)

        self.commands = CommandBar(self.profiles, self)
        self.commands.selected.connect(self._load_command)
        self.commands.save_requested.connect(lambda: self.commands.save(self._draft()))
        self.commands.repeat.clicked.connect(self._toggle_repeat)
        layout.addWidget(self.commands)
        self.send_editor = QPlainTextEdit()
        self.send_editor.setObjectName("sendEditor")
        self.send_editor.setPlaceholderText("Enter text, or in HEX mode e.g. 01 A0 FF ...")
        self.send_editor.setFixedHeight(104)
        self.send_editor.setToolTip("Save templates with ${name} parameters via Commands")
        layout.addWidget(self.send_editor)
        send_row = QHBoxLayout()
        send_row.setSpacing(10)
        self.send_mode = make_combo([("Send text", "text"), ("Send HEX", "hex")])
        self.send_mode.setFixedWidth(110)
        self.line_ending = make_combo(
            [
                ("No ending", "none"),
                ("LF  \\n", "lf"),
                ("CRLF  \\r\\n", "crlf"),
                ("CR  \\r", "cr"),
            ]
        )
        self.line_ending.setFixedWidth(114)
        self.line_ending.setCurrentIndex(1)
        self.line_ending.setToolTip(
            "The selected line ending is appended in both text and HEX modes"
        )
        self.clear_after_send = QCheckBox("Clear after send")
        self.send_button = QPushButton("Send  Ctrl+Enter")
        self.send_button.setObjectName("primary")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.clicked.connect(self._request_send)
        send_row.addWidget(self.send_mode)
        send_row.addWidget(self.line_ending)
        send_row.addWidget(self.clear_after_send)
        send_row.addStretch()
        send_row.addWidget(self.send_button)
        layout.addLayout(send_row)
        return card

    def _toggle_sidebar(self) -> None:
        if self.width() < 936:
            self._narrow_sidebar = not self.sidebar.isVisible()
        else:
            self._wide_sidebar = not self.sidebar.isVisible()
        self._fit_layout()

    def _fit_layout(self) -> None:
        narrow = self.width() < 936
        opened = self._narrow_sidebar if narrow else self._wide_sidebar
        self.sidebar_button.setChecked(opened)
        self.sidebar.setVisible(opened)
        self.monitor.setVisible(not (narrow and opened))
        self.back_button.setVisible(narrow)
        self.connection_title.setVisible(not narrow)
        self.sidebar.setFixedWidth(self.width() if narrow and opened else 306)
        width = self.width() - (306 if opened and not narrow else 0)
        compact = width < 900
        self.monitor_title.setVisible(not compact)
        direction = QBoxLayout.Direction
        self.toolbar.setDirection(direction.TopToBottom if compact else direction.LeftToRight)
        self.send_editor.setFixedHeight(68 if self.height() < 650 else 104)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, "monitor"):
            if event.size().width() < 936 and event.oldSize().width() >= 936:
                self._narrow_sidebar = False
            self._fit_layout()

    def _toggle_theme(self) -> None:
        next_theme = "dark" if self._theme.name == "light" else "light"
        self._apply_theme(next_theme)
        try:
            self._save_settings()
        except SerialToolError as exc:
            self._report_error(str(exc))

    def _apply_theme(self, name: str) -> None:
        self._flush_display()
        self._theme = get_theme(name)
        self.setStyleSheet(self._theme.stylesheet)
        self._log_highlighter.set_colors(self._theme.log_level_colors)
        icon_color = self._theme.icon_color
        self.refresh_button.setIcon(load_tinted_icon("refresh.svg", icon_color, 14))
        self.plot_button.setIcon(load_tinted_icon("plot.svg", icon_color, 14))
        self.clear_button.setIcon(load_tinted_icon("clear.svg", icon_color, 14))
        self.export_button.setIcon(load_tinted_icon("export.svg", icon_color, 14))
        self.plot_window.apply_theme(self._theme)
        self.protocol.setStyleSheet(self._theme.stylesheet)
        apply_window_titlebar_theme(self.protocol, self._theme)
        self.inspector.model.theme = self._theme
        self.inspector.list.viewport().update()
        self._folder_icon_label.setPixmap(
            load_tinted_icon("folder.svg", self._theme.muted_icon_color, 14).pixmap(14, 14)
        )
        if self._theme.name == "light":
            self.theme_button.setText("Dark")
            self.theme_button.setIcon(load_tinted_icon("moon.svg", icon_color, 14))
        else:
            self.theme_button.setText("Light")
            self.theme_button.setIcon(load_tinted_icon("sun.svg", icon_color, 14))
        self._update_badge_style(self.service.state.value)
        self._update_recording_ui()
        apply_window_titlebar_theme(self, self._theme)

    def _fit_screen(self) -> None:
        if not self.windowHandle() or not self.screen() or self.isMaximized() or self.isMinimized():
            return
        area = self.screen().availableGeometry()
        if area.contains(self.frameGeometry()):
            return
        margins = self.windowHandle().frameMargins()
        self.resize(self.size().boundedTo(area.marginsRemoved(margins).size()))
        rect = self.frameGeometry()
        self.move(
            max(area.left(), min(rect.left(), area.right() - rect.width() + 1)),
            max(area.top(), min(rect.top(), area.bottom() - rect.height() + 1)),
        )

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._watch_screen:
            self._watch_screen = True
            self.windowHandle().screenChanged.connect(self._fit_screen)
            self._fit_screen()
        apply_window_titlebar_theme(self, self._theme)

    def _spawn(self, operation: Coroutine[Any, Any, None]) -> None:
        if self._closing:
            operation.close()
            return
        task = asyncio.create_task(self._execute(operation))
        self._tasks.add(task)
        task.add_done_callback(self._task_done)

    async def _execute(self, operation: Coroutine[Any, Any, None]) -> None:
        try:
            await operation
        except (SerialToolError, OSError) as exc:
            self._report_error(str(exc))

    def _task_done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error(
                "Unhandled UI task error",
                exc_info=(type(error), error, error.__traceback__),
            )
            self._report_error(f"Internal error: {error}")

    async def _refresh_ports(self, auto: bool = False) -> None:
        if self._scanning or self._closing or self.port_combo.view().isVisible():
            return
        self._scanning = True
        if not auto:
            self.refresh_button.setEnabled(False)
        try:
            ports = await self.service.available_ports()
            if self._closing or self.port_combo.view().isVisible():
                return
            if auto and ports == self._ports:
                return
            self._ports = ports
            current = self._selected_port()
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
            if self.service.state == ConnectionState.DISCONNECTED:
                self.statusBar().showMessage(
                    f"Found {len(ports)} port(s) · select one, then connect"
                    if ports
                    else "No ports found · waiting for a device"
                )
        except SerialToolError as exc:
            if not auto:
                raise
            self.statusBar().showMessage(str(exc), 3000)
        finally:
            self._scanning = False
            self.refresh_button.setEnabled(
                self.service.state == ConnectionState.DISCONNECTED and not self._closing
            )

    def _port_info(self) -> None:
        self.port_combo.setToolTip(self.port_combo.currentText() or "Select an available port")

    def _selected_port(self) -> str:
        return self.port_combo.currentData() or ""

    def _config(self) -> SerialConfig:
        try:
            baudrate = int(self.baud_combo.currentText().strip())
        except ValueError as exc:
            raise SerialToolError("Enter a valid integer baud rate.") from exc
        config = SerialConfig(
            port=self._selected_port(),
            baudrate=baudrate,
            bytesize=int(self.data_bits.currentData()),
            parity=self.parity.currentData(),
            stopbits=float(self.stop_bits.currentData()),
            flow_control=self.flow_control.currentData(),
        )
        config.validate()
        return config

    async def _toggle_connection(self) -> None:
        if self.service.state == ConnectionState.CONNECTED:
            self._stop_repeat()
            await self.service.disconnect()
        elif self.service.state == ConnectionState.DISCONNECTED:
            config = self._config()
            self._save_settings()
            await self.service.connect(
                config,
                self.log_directory,
                record_logs=self.recording_checkbox.isChecked(),
                capture_raw=self.raw_checkbox.isChecked(),
            )

    def _update_badge_style(self, state: str) -> None:
        connected = state == ConnectionState.CONNECTED
        disconnected = state == ConnectionState.DISCONNECTED
        color = (
            self._theme.badge_connected
            if connected
            else self._theme.badge_transition
            if not disconnected
            else self._theme.badge_disconnected
        )
        self.badge.setStyleSheet(f"color: {color};")

    def _on_state_changed(self, state: str) -> None:
        connected = state == ConnectionState.CONNECTED
        disconnected = state == ConnectionState.DISCONNECTED
        labels = {
            ConnectionState.DISCONNECTED: "Disconnected",
            ConnectionState.CONNECTING: "Connecting...",
            ConnectionState.CONNECTED: "Connected",
            ConnectionState.DISCONNECTING: "Disconnecting...",
        }
        self.badge.setText(f"●  {labels[state]}")
        self._update_badge_style(state)
        for control in self._connection_controls:
            control.setEnabled(disconnected and not self._closing)
        self._update_recording_ui()
        self.connect_button.setEnabled((connected or disconnected) and not self._closing)
        self.connect_button.setText("Disconnect" if connected else "Connect")
        self.connect_button.setObjectName("danger" if connected else "primary")
        self.connect_button.style().unpolish(self.connect_button)
        self.connect_button.style().polish(self.connect_button)
        self._session += 1
        self._connected_at = time.monotonic() if connected else None
        self.duration.setText("00:00:00" if connected else "")
        self._stop_repeat()
        if connected:
            self._narrow_sidebar = False
            self._fit_layout()
            self.protocol.start_session()
            self.plot_window.start_session()
            self._plot_gap = False
            self._rx_bytes = self._tx_bytes = self._last_rx = 0
            self._update_counters()
            self._reset_decoders()
            self._plot_parser.reset(self.encoding_combo.currentText())
            self._append_system(
                f"Connected to {self._selected_port()} @ {self.baud_combo.currentText()} baud"
            )
        elif disconnected:
            if self.display_mode.currentData() == "text" and not self.pause.isChecked():
                for direction, decoder in self._decoders.items():
                    tail = decoder.decode(b"", final=True)
                    if tail:
                        self._append_stream(direction, tail, timestamp())
            self.protocol.finish()
            tail_points = self._plot_parser.flush()
            if tail_points and self.plot_window.capturing:
                self.plot_window.append_points(tail_points, self._last_host_ms)
            self._flush_display()
            self._plot_parser.reset(self.encoding_combo.currentText())
            self._reset_decoders()
        self.statusBar().showMessage(labels[state])

    def _draft(self) -> Command:
        return Command(
            "",
            "",
            self.send_editor.toPlainText(),
            self.send_mode.currentData(),
            self.line_ending.currentData(),
            self.commands.confirm.isChecked(),
        )

    def _load_command(self, cmd: Command) -> None:
        if self._repeat_job is not None:
            return
        if not cmd.name:
            self.commands.source = None
        self.send_editor.setPlainText(cmd.body)
        self.send_mode.setCurrentIndex(self.send_mode.findData(cmd.mode))
        self.line_ending.setCurrentIndex(self.line_ending.findData(cmd.ending))
        self.commands.confirm.setChecked(cmd.confirm)
        self.send_editor.setFocus()

    def _send_controls(self) -> None:
        active = self._repeat_job is not None
        ready = self.service.state == ConnectionState.CONNECTED and not self._closing
        self.send_button.setEnabled(ready and not active and not self._sending)
        self.commands.repeat.setEnabled(ready and (active or not self._sending))
        self.stop_repeat.setVisible(active)
        self.commands.repeat.setChecked(active)
        self.commands.repeat.setText("Stop" if active else "Repeat")
        for widget in (
            self.commands.interval,
            self.commands.library,
            self.commands.confirm,
            self.send_mode,
            self.line_ending,
            self.encoding_combo,
        ):
            widget.setEnabled(not active)
        self.commands.recent.setEnabled(bool(self.commands.history) and not active)
        self.send_editor.setReadOnly(active)

    def _prepare(self, repeat: bool, cmd: Command) -> tuple[Command, bytes] | None:
        if cmd.parameters:
            raise SerialToolError(
                "Unfilled parameters. Save this template under Commands, then select it "
                "to enter values before sending."
            )
        data = encode_payload(cmd.body, cmd.mode, self.encoding_combo.currentText(), cmd.ending)
        if cmd.confirm or repeat:
            prompt = f"Send {len(data)} bytes to {self._selected_port()}?"
            if repeat:
                prompt = (
                    f"Repeat {len(data)} bytes on {self._selected_port()} with "
                    f"{self.commands.interval.value()} ms between writes until stopped?"
                )
            box = QMessageBox(self)
            box.setWindowTitle("Confirm transmission")
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setText(prompt)
            box.setInformativeText(
                f"{cmd.mode.upper()} · {cmd.ending.upper()}\n"
                + cmd.body[:200]
                + ("…" if len(cmd.body) > 200 else "")
            )
            buttons = QMessageBox.StandardButton
            box.setStandardButtons(buttons.Yes | buttons.No)
            box.setDefaultButton(buttons.No)
            if box.exec() != buttons.Yes:
                return None
        return cmd, data

    def _request_send(self) -> None:
        if not self.send_button.isEnabled() or not self.monitor.isVisible():
            return
        session = self._session
        try:
            prepared = self._prepare(False, self._draft())
        except SerialToolError as exc:
            self._report_error(str(exc))
            return
        if prepared and session == self._session and not self._closing:
            self._sending = True
            self._send_controls()
            self._spawn(self._send(session, prepared))

    async def _send(
        self, session: int | None = None, prepared: tuple[Command, bytes] | None = None
    ) -> None:
        try:
            if session is not None and session != self._session:
                return
            if prepared is None:
                prepared = self._prepare(False, self._draft())
            if prepared is None or self._repeat_job is not None:
                return
            cmd, data = prepared
            await self.service.send(data)
            self.commands.remember(cmd)
            if self.clear_after_send.isChecked() and self._draft() == cmd:
                self.send_editor.clear()
        finally:
            self._sending = False
            self._send_controls()

    def _toggle_repeat(self) -> None:
        if self._repeat_job is not None:
            self._stop_repeat()
            return
        session = self._session
        try:
            prepared = self._prepare(True, self._draft())
            if prepared and session == self._session and not self._closing:
                self._repeat_job = prepared
                self._repeat_tick()
        except SerialToolError as exc:
            self._report_error(str(exc))
        finally:
            self._send_controls()

    def _stop_repeat(self) -> None:
        self._repeat_job = None
        self._repeat_timer.stop()
        self._send_controls()

    def _repeat_tick(self) -> None:
        if self._repeat_job is not None and not self._sending:
            self._sending = True
            self._spawn(self._repeat_once(self._repeat_job))

    async def _repeat_once(self, job: tuple[Command, bytes]) -> None:
        try:
            if self._repeat_job is not job:
                return
            cmd, data = job
            await self.service.send(data)
            self.commands.remember(cmd)
            if self._repeat_job is job:
                self._repeat_timer.start(self.commands.interval.value())
        finally:
            self._sending = False
            if self._repeat_job is job and not self._repeat_timer.isActive():
                self._stop_repeat()
            self._send_controls()

    def _open_protocol(self):
        self.protocol_button.setChecked(self.protocol.active)
        self.protocol.show()
        self.protocol.raise_()
        self.protocol.activateWindow()

    def _apply_protocol(self):
        self.plot_window.save_project(self.profiles)
        self._load_plot_source()

    def _load_plot_source(self):
        cfg = self.protocol.parser.protocol if self.protocol.active else None
        self.protocol_button.setChecked(self.protocol.active)
        self.protocol_button.setToolTip("Binary RX active" if cfg else "Configure binary RX")
        self._plot_parser.reset(self.encoding_combo.currentText())
        self._plot_gap = False
        self.plot_window.load_project(self.profiles, cfg)

    def _append_recovered(self, points):
        if self.plot_window.capturing and not self._plot_gap:
            self.plot_window.append_points(points, self._last_host_ms)

    def _on_data(self, direction: str, data: bytes, recorded_at: str) -> None:
        if direction == "RX":
            self._rx_bytes += len(data)
            # Inspect all binary RX, even when background plot rendering is disabled.
            binary = self.protocol.feed(data) if self.protocol.active else None
            if self.plot_window.capturing:
                if self._plot_gap:
                    self.plot_window.canvas.axis.boundary("capture resumed")
                    self._plot_gap = False
                self._last_host_ms = datetime.fromisoformat(recorded_at).timestamp() * 1000
                points = binary if binary is not None else self._plot_parser.feed(data)
                if points:
                    self.plot_window.append_points(points, self._last_host_ms)
            elif not self._plot_gap:
                self._plot_parser.reset(keep_frame=True)
                self._plot_gap = True
        else:
            self._tx_bytes += len(data)
        if not self._display_timer.isActive():
            self._display_timer.start()
        if self.pause.isChecked():
            return
        if self.display_mode.currentData() == "hex":
            prefix = self._data_prefix(direction, recorded_at)
            color = self._theme.rx_color if direction == "RX" else self._theme.tx_color
            self._append_text(prefix + data.hex(" ").upper(), color)
        else:
            text = self._decoders[direction].decode(data)
            if text:
                self._append_stream(direction, visible_controls(text), recorded_at)

    def _data_prefix(self, direction: str, recorded_at: str) -> str:
        clock = recorded_at[11:23]
        prefix = f"[{clock}] " if self.timestamps.isChecked() else ""
        return prefix + f"{direction}  "

    def _append_stream(self, direction: str, text: str, recorded_at: str) -> None:
        prefix = self._data_prefix(direction, recorded_at)
        start_record = self._active_text_direction != direction
        line_start = start_record
        fragments = text.split("\n")
        output = []
        for index, fragment in enumerate(fragments):
            if not fragment and index == len(fragments) - 1:
                break
            if line_start:
                output.append(prefix)
            output.append(fragment)
            if index < len(fragments) - 1:
                output.append("\n")
                line_start = True
            else:
                line_start = False
        self._active_text_direction = None if line_start else direction
        color = self._theme.rx_color if direction == "RX" else self._theme.tx_color
        self._write_display("".join(output), color, start_record=start_record)

    def _append_text(self, text: str, color: str) -> None:
        self._write_display(text, color, start_record=True)
        self._active_text_direction = None

    def _write_display(self, text: str, color: str, *, start_record: bool) -> None:
        if not text:
            return
        if self._pending_text and color != self._pending_color:
            self._flush_display()
        if not self._pending_text:
            self._pending_start = start_record
            self._pending_color = color
        elif start_record and not self._pending_text[-1].endswith("\n"):
            self._pending_text.append("\n")
            self._pending_size += 1
        self._pending_text.append(text)
        self._pending_size += len(text)
        if self._pending_size >= 8192:
            self._flush_display()
        elif not self._display_timer.isActive():
            self._display_timer.start()

    def _flush_display(self) -> None:
        self._display_timer.stop()
        self._update_counters()
        if not self._pending_text:
            return
        text = "".join(self._pending_text)
        self._pending_text.clear()
        self._pending_size = 0
        start_record = self._pending_start
        color = self._pending_color
        scrollbar = self.terminal.verticalScrollBar()
        position = scrollbar.value()
        cursor = QTextCursor(self.terminal.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if start_record and cursor.block().length() > 1:
            cursor.insertBlock()
        char_format = QTextCharFormat()
        char_format.setForeground(QColor(color))
        cursor.insertText(text, char_format)
        excess = self.terminal.document().characterCount() - 2_000_000
        if excess > 0:
            trim = QTextCursor(self.terminal.document())
            trim.setPosition(0)
            trim.setPosition(excess, QTextCursor.MoveMode.KeepAnchor)
            trim.removeSelectedText()
        if self.autoscroll.isChecked():
            scrollbar.setValue(scrollbar.maximum())
        else:
            scrollbar.setValue(position)

    def _append_system(self, message: str) -> None:
        self._append_text(f"SYS  {message}", self._theme.sys_color)
        self._flush_display()

    def _on_service_error(self, message: str) -> None:
        logger.error("%s", message)
        self._append_text(f"ERR  {message}", self._theme.err_color)
        self._flush_display()
        self.statusBar().showMessage(message)

    def _report_error(self, message: str) -> None:
        self._on_service_error(message)
        if not self._closing:
            dialog = QMessageBox(QMessageBox.Icon.Warning, "Operation failed", message, parent=self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.open()

    def _update_counters(self) -> None:
        self.rx_label.setText(f"RX  {self._rx_bytes:,} B")
        self.tx_label.setText(f"TX  {self._tx_bytes:,} B")

    def _update_rate(self) -> None:
        if self._connected_at is not None:
            elapsed = int(time.monotonic() - self._connected_at)
            hours, seconds = divmod(elapsed, 3600)
            minutes, seconds = divmod(seconds, 60)
            self.duration.setText(f"{hours:02}:{minutes:02}:{seconds:02}")
        self.rate_label.setText(f"{self._rx_bytes - self._last_rx:,} B/s")
        self._last_rx = self._rx_bytes

    def _reset_decoders(self) -> None:
        for decoder in self._decoders.values():
            decoder.reset(self.encoding_combo.currentText())
        self._active_text_direction = None

    def _encoding_changed(self, encoding: str) -> None:
        self.service.encoding = encoding
        self._plot_parser.reset(encoding, keep_frame=True)
        self._reset_decoders()

    async def _write_csv(self, path: Path, basis: str, unit: str, snapshot: Snapshot) -> None:
        await asyncio.to_thread(write_csv, path, basis, unit, snapshot)
        self.statusBar().showMessage(f"Plot exported: {path}", 5000)

    def _open_plot_window(self) -> None:
        self.plot_window.show()
        self.plot_window.raise_()
        self.plot_window.activateWindow()

    def _set_wrap(self, checked: bool) -> None:
        self.terminal.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth
            if checked
            else QPlainTextEdit.LineWrapMode.NoWrap
        )

    def _pause_changed(self, paused: bool) -> None:
        self._reset_decoders()
        if paused:
            suffix = (
                "recording continues"
                if self.service.recording or self.service.capturing
                else "recording is off"
            )
            self._append_system(f"Display paused, {suffix}")
        else:
            self._append_system("Display resumed")

    def _find_logs(self):
        self._flush_display()
        self.inspector.open_search()

    def _bookmark_line(self):
        self._flush_display()
        self.inspector.toggle_block(self.terminal.textCursor().block())
        self.statusBar().showMessage("Bookmark toggled · Ctrl+F to view", 2500)

    def _clear_terminal(self) -> None:
        self._flush_display()
        self.terminal.clear()
        self.inspector.refresh()
        self._reset_decoders()

    def _on_journal_started(self, path: str) -> None:
        self._log_path = Path(path)
        self.log_label.setText(self._log_path.name)
        self.log_label.setToolTip(path)
        self._append_system(f"Log: {path}")

    def _capture_changed(self, active: bool) -> None:
        if active:
            path = self.service.capture_path
            self.capture_label.setText(path.name)
            self.capture_label.setToolTip(str(path))
            self.capture_label.show()
            self._append_system(f"Raw capture: {path}")
        self._update_recording_ui()

    def _request_capture(self, enabled: bool) -> None:
        if self.service.state == ConnectionState.CONNECTED:
            self._capture_pending = True
            self._spawn(self._set_capture(enabled))
        self._update_recording_ui()

    async def _set_capture(self, enabled: bool) -> None:
        try:
            await self.service.set_capture(enabled, self.log_directory)
        finally:
            with QSignalBlocker(self.raw_checkbox):
                self.raw_checkbox.setChecked(self.service.capturing)
            self._capture_pending = False
            self._update_recording_ui()

    def _request_recording(self, enabled: bool) -> None:
        if self.service.state == ConnectionState.CONNECTED:
            self._recording_pending = True
            self._update_recording_ui()
            self._spawn(self._set_recording(enabled))
        else:
            self._update_recording_ui()

    async def _set_recording(self, enabled: bool) -> None:
        try:
            await self.service.set_recording(enabled, self.log_directory)
        finally:
            with QSignalBlocker(self.recording_checkbox):
                self.recording_checkbox.setChecked(self.service.recording)
            self._recording_pending = False
            self._update_recording_ui()

    def _update_recording_ui(self) -> None:
        ready = (
            self.service.state in (ConnectionState.DISCONNECTED, ConnectionState.CONNECTED)
            and not self._closing
            and not self._recording_pending
            and not self._capture_pending
        )
        self.recording_checkbox.setEnabled(ready)
        self.raw_checkbox.setEnabled(ready)
        self.choose_directory_button.setEnabled(
            ready and not self.service.recording and not self.service.capturing
        )
        if self._recording_pending or self._capture_pending:
            text, bg, fg = "● Switching...", self._theme.rec_ready_bg, self._theme.rec_ready_fg
        elif self.service.recording or self.service.capturing:
            kinds = [
                name
                for name, on in (("TXT", self.service.recording), ("RAW", self.service.capturing))
                if on
            ]
            text, bg, fg = "● " + " + ".join(kinds), self._theme.rec_on_bg, self._theme.rec_on_fg
        elif self.recording_checkbox.isChecked() or self.raw_checkbox.isChecked():
            text, bg, fg = "● Ready", self._theme.rec_ready_bg, self._theme.rec_ready_fg
        else:
            text, bg, fg = "● Off", self._theme.rec_off_bg, self._theme.rec_off_fg
        self.recording_status.setText(text)
        self.recording_status.setStyleSheet(f"background: {bg}; color: {fg};")

    def _choose_log_directory(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose log folder", str(self.log_directory))
        if path:
            self.log_directory = Path(path)
            self.directory_label.setText(path)
            self.directory_label.setToolTip(path)
            try:
                self._save_settings()
            except SerialToolError as exc:
                self._report_error(str(exc))

    async def _open_log_directory(self) -> None:
        directory = self._log_path.parent if self._log_path else self.log_directory
        await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(directory))):
            raise SerialToolError(f"Cannot open folder: {directory}")

    def _export_view(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(
            self, "Export current view", "serial_view.txt", "Text files (*.txt)"
        )
        if filename:
            self._flush_display()
            self._spawn(self._write_export(Path(filename), self.terminal.toPlainText()))

    async def _write_export(self, path: Path, content: str) -> None:
        await asyncio.to_thread(path.write_text, content, encoding="utf-8")
        self.statusBar().showMessage(f"View exported: {path}")

    def _restore_settings(self) -> None:
        settings = self._settings
        self._theme = get_theme(settings.value("theme", DEFAULT_THEME, type=str))
        if settings.contains("geometry"):
            self.restoreGeometry(settings.value("geometry"))

        self._wide_sidebar = settings.value("sidebar", True, type=bool)
        self._fit_layout()
        self._restore_project()

    def _switch_project(self, key: str) -> None:
        old = self.profiles.current
        if key == old:
            return
        if self.service.state != ConnectionState.DISCONNECTED or self._closing:
            self.profiles.select(old)
            return
        try:
            self._save_settings()
        except SerialToolError as exc:
            self.profiles.select(old)
            self._report_error(str(exc))
            return
        self._stop_repeat()
        self.profiles.select(key)
        self.recording_checkbox.setChecked(False)
        self.raw_checkbox.setChecked(False)
        self.commands.reload()
        self.send_editor.clear()
        self.pause.setChecked(False)
        self._clear_terminal()
        self.inspector.clear_filters()
        self._rx_bytes = self._tx_bytes = self._last_rx = 0
        self._update_counters()
        self._update_rate()
        self._log_path = None
        self.log_label.setText("No log file yet")
        self.log_label.setToolTip("")
        self.capture_label.hide()
        self.capture_label.setText("")
        self.capture_label.setToolTip("")
        self._plot_parser.reset()
        self._restore_project()
        self._ports = None
        self._spawn(self._refresh_ports())
        self._update_recording_ui()

    def _restore_project(self):
        settings = self.profiles
        self.protocol.load_project(settings)
        self._load_plot_source()
        self.port_combo.clear()
        port = settings.value("port", "", type=str)
        if port and "://" not in port:
            self.port_combo.addItem(f"{port} — last used", port)
            self.port_combo.setCurrentIndex(0)
        self.baud_combo.setCurrentText(settings.value("baudrate", "115200", type=str))
        for key, combo in self._persisted_combos().items():
            stored = settings.value(key, self._defaults[key], type=str)
            index = combo.findData(stored)
            if index >= 0:
                combo.setCurrentIndex(index)
        encoding = settings.value("encoding", "utf-8", type=str)
        if encoding in ENCODINGS:
            self.encoding_combo.setCurrentText(encoding)
        self.log_directory = Path(
            settings.value("log_directory", str(self.default_log_directory), type=str)
        )
        self.directory_label.setText(str(self.log_directory))
        self.directory_label.setToolTip(str(self.log_directory))
        for key, checkbox in self._persisted_checks().items():
            checkbox.setChecked(settings.value(key, self._check_defaults[key], type=bool))

    def _persisted_combos(self) -> dict[str, QComboBox]:
        return {
            "bytesize": self.data_bits,
            "parity": self.parity,
            "stopbits": self.stop_bits,
            "flow_control": self.flow_control,
            "display_mode": self.display_mode,
            "send_mode": self.send_mode,
            "line_ending": self.line_ending,
        }

    def _persisted_checks(self) -> dict[str, QAbstractButton]:
        return {
            "timestamps": self.timestamps,
            "autoscroll": self.autoscroll,
            "wrap": self.wrap,
            "clear_after_send": self.clear_after_send,
        }

    def _save_settings(self) -> None:
        settings = self._settings
        settings.setValue("theme", self._theme.name)
        settings.setValue("geometry", self.saveGeometry())
        settings.setValue("sidebar", self._wide_sidebar)
        settings = self.profiles
        self.plot_window.save_project(settings)
        settings.setValue("port", self._selected_port())
        settings.setValue("baudrate", self.baud_combo.currentText())
        settings.setValue("encoding", self.encoding_combo.currentText())
        settings.setValue("log_directory", str(self.log_directory))
        for key, combo in self._persisted_combos().items():
            settings.setValue(key, combo.currentData())
        for key, checkbox in self._persisted_checks().items():
            settings.setValue(key, checkbox.isChecked())
        settings.check_saved()

    def closeEvent(self, event) -> None:
        if self.finished.is_set():
            event.accept()
            return
        event.ignore()
        if not self._closing:
            self._closing = True
            self._rate_timer.stop()
            self._scan_timer.stop()
            self._stop_repeat()
            self.inspector.close()
            self.protocol.close()
            self.plot_window.force_close()
            self.centralWidget().setEnabled(False)
            task = asyncio.create_task(self._finish_close())
            task.add_done_callback(self._task_done)

    async def _finish_close(self) -> None:
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
        await self.service.shutdown()
        self._flush_display()
        try:
            self._save_settings()
        except SerialToolError as exc:
            self._on_service_error(str(exc))
        self.finished.set()
        self.close()
