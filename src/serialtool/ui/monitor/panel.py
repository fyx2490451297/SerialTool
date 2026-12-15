from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from serialtool.core.models import ENCODINGS
from serialtool.ui.commands.send_bar import CommandBar
from serialtool.ui.common.widgets import (
    make_combo,
    make_divider,
    make_label,
    make_pill,
)
from serialtool.ui.logging.inspector import LogInspector
from serialtool.ui.monitor.terminal import Terminal


class MonitorPanel(QFrame):
    notice = pyqtSignal(str, int)

    def __init__(self, theme):
        super().__init__()
        self._theme = theme
        self.setObjectName("monitor")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 16)
        layout.setSpacing(12)

        self.header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        top = QHBoxLayout()
        self.header.addLayout(top)
        self.sidebar_button = make_pill("", True, "Show or hide connection settings")
        self.sidebar_button.setAccessibleName("Connection")
        self.sidebar_button.setFixedSize(32, 32)
        self.sidebar_button.setStyleSheet("padding: 0;")
        top.setSpacing(10)
        top.addWidget(self.sidebar_button)
        self.monitor_title = make_label("Serial monitor", "section")
        top.addWidget(self.monitor_title)
        self.find_button = QPushButton("Find")
        self.find_button.setToolTip("Search and filter monitor lines (Ctrl+F)")
        self.find_button.setFixedHeight(32)
        top.addSpacing(6)
        top.addWidget(self.find_button)
        self.protocol_button = make_pill("Protocol")
        self.protocol_button.setFixedHeight(32)
        top.addWidget(self.protocol_button)
        top.addStretch()
        self.rx_label = make_label("RX  0 B", "metric")
        self.tx_label = make_label("TX  0 B", "metric")
        self.rate_label = make_label("0 B/s", "muted")
        top = QHBoxLayout()
        self.header.addLayout(top)
        top.addWidget(self.rx_label)
        top.addSpacing(16)
        top.addWidget(self.tx_label)
        top.addSpacing(16)
        top.addWidget(self.rate_label)
        layout.addLayout(self.header)

        self.toolbar = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.options = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.toolbar.addLayout(self.options)
        toolbar = QHBoxLayout()
        self.options.addLayout(toolbar)
        toolbar.setSpacing(8)
        self.display_mode = make_combo([("Text", "text"), ("HEX", "hex")])
        self.display_mode.setFixedWidth(78)
        self.display_mode.setToolTip(
            "Display format for RX and TX echo; TXT logs always contain decoded text"
        )
        self.encoding_combo = QComboBox()
        self.encoding_combo.setFixedWidth(98)
        self.encoding_combo.addItems(list(ENCODINGS))
        self.encoding_combo.setToolTip("Encoding for text RX, TX and logs")

        self.timestamps = make_pill("Timestamps", checked=True)
        self.autoscroll = make_pill("Auto-scroll", checked=True)
        self.wrap = make_pill("Wrap", checked=True)
        self.wrap.toggled.connect(self._set_wrap)
        self.pause = make_pill(
            "Pause",
            checked=False,
            tooltip="Screen output is not buffered while paused; active logging is unaffected",
        )

        toolbar.addWidget(self.display_mode)
        toolbar.addWidget(self.encoding_combo)
        toolbar.addSpacing(4)
        self.divider = make_divider(vertical=True)
        toolbar.addWidget(self.divider)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(5)
        self.options.addLayout(toolbar)
        for widget in (self.timestamps, self.autoscroll, self.wrap, self.pause):
            widget.setFixedHeight(34)
            toolbar.addWidget(widget)
        toolbar.addStretch()

        self.plot_button = QPushButton("Plot")
        self.plot_button.setIconSize(QSize(14, 14))
        self.plot_button.setToolTip(
            "Open real-time waveform plot window (parses lines like >ch1:1.2,ch2:3.4)"
        )
        self.clear_button = QPushButton("Clear")
        self.clear_button.setIconSize(QSize(14, 14))
        self.clear_button.setToolTip("Clear terminal (Ctrl+L)")
        self.clear_button.clicked.connect(self.clear_terminal)
        self.export_button = QPushButton("Export")
        self.export_button.setIconSize(QSize(14, 14))
        self.export_button.setToolTip(
            "Export the current view as TXT; session logging is controlled by Record log"
        )
        self._toolbar_actions = (self.plot_button, self.clear_button, self.export_button)
        for action in self._toolbar_actions:
            action.setFixedHeight(34)
            action.setAccessibleName(action.text())
        actions = QHBoxLayout()
        actions.setSpacing(5)
        actions.addStretch()
        for action in self._toolbar_actions:
            actions.addWidget(action)
        self.toolbar.addLayout(actions)
        layout.addLayout(self.toolbar)

        self.terminal = Terminal(
            self._theme,
            self.display_mode,
            self.encoding_combo,
            self.pause,
            self.timestamps,
            self.autoscroll,
        )
        self.display_mode.currentIndexChanged.connect(self.terminal.reset_decoders)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(14)
        self.terminal.setMinimumHeight(64)
        self.splitter.addWidget(self.terminal)
        composer = QWidget()
        self.splitter.addWidget(composer)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.splitterMoved.connect(self._remember_editor_height)
        self._editor_height = None
        layout.addWidget(self.splitter, 1)
        handle = self.splitter.handle(1)
        handle.setToolTip("Drag to resize the send area")
        grip = QFrame()
        grip.setObjectName("resizeGrip")
        grip.setFixedSize(40, 4)
        grip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        grip_layout = QHBoxLayout(handle)
        grip_layout.setContentsMargins(0, 0, 0, 0)
        grip_layout.addWidget(grip, alignment=Qt.AlignmentFlag.AlignCenter)

        layout = QVBoxLayout(composer)
        layout.setContentsMargins(0, 0, 0, 0)
        self.composer_layout = layout
        self.inspector = LogInspector(self)
        self.find_button.clicked.connect(self._find_logs)
        for key, callback in (
            ("Ctrl+F", self._find_logs),
            ("Ctrl+B", self._bookmark_line),
            ("Ctrl+L", self.clear_terminal),
        ):
            action = QAction(self)
            action.setShortcut(QKeySequence(key))
            action.triggered.connect(callback)
            self.addAction(action)

        self.commands = CommandBar(self)
        layout.addWidget(self.commands)
        self.send_editor = QPlainTextEdit()
        self.send_editor.setObjectName("sendEditor")
        self.send_editor.setPlaceholderText("Enter text, or in HEX mode e.g. 01 A0 FF ...")
        self.send_editor.setMinimumHeight(42)
        self.send_editor.setToolTip("Save templates with ${name} parameters via Commands")
        layout.addWidget(self.send_editor, 1)
        self.send_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        send_row = QHBoxLayout()
        self.send_layout.addLayout(send_row)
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
        self.send_button.setFixedHeight(34)
        self.send_button.setObjectName("primary")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        send_row.addWidget(self.send_mode)
        send_row.addWidget(self.line_ending)
        send_row.addStretch()
        send_row = QHBoxLayout()
        self.send_layout.addLayout(send_row)
        send_row.setSpacing(10)
        send_row.addStretch()
        send_row.addWidget(self.clear_after_send)
        send_row.addWidget(self.send_button)
        layout.addLayout(self.send_layout)

    def _remember_editor_height(self):
        self._editor_height = self.send_editor.height()

    def fit_controls(self, width, height):
        stacked = width < 580
        self.monitor_title.setVisible(not stacked)
        direction = QBoxLayout.Direction
        self.toolbar.setDirection(direction.TopToBottom if stacked else direction.LeftToRight)
        for row in (self.header, self.options, self.send_layout, self.commands.layout()):
            row.setDirection(direction.TopToBottom if stacked else direction.LeftToRight)
            row.setSpacing(4 if stacked else 8)
        icons_only = not stacked and width < 810
        inset = 14 if width < 594 else 22
        margins = (8, 6, 8, 6) if stacked else (inset, 18, inset, 16)
        self.layout().setContentsMargins(*margins)
        self.layout().setSpacing(5 if stacked else 12)
        self.composer_layout.setSpacing(5 if stacked else 10)
        compact = height < 614
        mode = (stacked, compact)
        if getattr(self, "_composer_mode", None) != mode:
            self._composer_mode = mode
            self.commands.layout().activate()
            self.composer_layout.activate()
            default_height = 42 if stacked and compact else 68 if compact else 104
            editor_height = self._editor_height or default_height
            controls = (
                self.composer_layout.minimumSize().height() - self.send_editor.minimumHeight()
            )
            self.splitter.setSizes([height, controls + editor_height])
        # Keep the terminal at the same height when the right panel opens.
        # Compress labels before resorting to extra rows on small displays.
        mode = (stacked, icons_only)
        if getattr(self, "_toolbar_mode", None) == mode:
            return
        self._toolbar_mode = mode
        self.divider.setVisible(not stacked and not icons_only)
        self.toolbar.setSpacing(5 if icons_only else 8)
        for button in (self.timestamps, self.autoscroll, self.wrap, self.pause):
            button.setStyleSheet("padding: 5px 5px;" if stacked or icons_only else "")
        for button in self._toolbar_actions:
            button.setText("" if icons_only else button.accessibleName())
            button.setStyleSheet("padding: 6px 5px;" if icons_only else "padding: 6px 9px;")

    def _set_wrap(self, checked: bool) -> None:
        self.terminal.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth
            if checked
            else QPlainTextEdit.LineWrapMode.NoWrap
        )

    def _find_logs(self):
        self.terminal.flush()
        self.inspector.open_search()

    def _bookmark_line(self):
        self.terminal.flush()
        self.inspector.toggle_block(self.terminal.textCursor().block())
        self.notice.emit("Bookmark toggled · Ctrl+F to view", 2500)

    def clear_terminal(self) -> None:
        self.terminal.flush()
        self.terminal.clear()
        self.inspector.refresh()
        self.terminal.reset_decoders()
