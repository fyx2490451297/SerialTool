import asyncio
import logging
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QSettings, QSignalBlocker, QStandardPaths, Qt, QTimer, QUrl
from PyQt6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QFont,
    QIntValidator,
    QKeySequence,
    QTextCharFormat,
    QTextCursor,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from serialtool.core.codec import DisplayDecoder, encode_payload
from serialtool.core.models import (
    BAUD_RATES,
    ENCODINGS,
    ConnectionState,
    SerialConfig,
    SerialToolError,
)
from serialtool.services.journal import timestamp
from serialtool.services.serial_service import SerialService
from serialtool.ui.log_highlighter import LogHighlighter
from serialtool.ui.theme import STYLESHEET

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


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self.setWindowTitle("SerialTool · 串口助手")
        self.setFixedSize(1220, 820)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, False)
        self.setStyleSheet(STYLESHEET)
        self.finished = asyncio.Event()
        self._closing = False
        self._recording_pending = False
        self._tasks: set[asyncio.Task[None]] = set()
        self._rx_bytes = 0
        self._tx_bytes = 0
        self._last_rx = 0
        self._settings = settings if settings is not None else QSettings("SerialTool", "SerialTool")
        data_directory = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppLocalDataLocation
        )
        self.log_directory = Path(data_directory) / "logs"
        self._log_path: Path | None = None
        self._decoders = {"RX": DisplayDecoder(), "TX": DisplayDecoder()}
        self._active_text_direction: str | None = None
        self.service = SerialService(self)
        self._build_ui()
        self._restore_settings()
        self.service.state_changed.connect(self._on_state_changed)
        self.service.data_received.connect(self._on_data)
        self.service.error_occurred.connect(self._on_service_error)
        self.service.journal_started.connect(self._on_journal_started)
        self.service.recording_changed.connect(lambda _: self._update_recording_ui())
        self._on_state_changed(ConnectionState.DISCONNECTED)
        self._rate_timer = QTimer(self)
        self._rate_timer.timeout.connect(self._update_rate)
        self._rate_timer.start(1000)
        QTimer.singleShot(0, lambda: self._spawn(self._refresh_ports()))

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(22, 20, 22, 14)
        layout.setSpacing(18)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(make_label("SERIAL TOOL", "title"))
        titles.addWidget(make_label("异步串口监视器  /  可选日志记录与等级着色", "subtitle"))
        header.addLayout(titles)
        header.addStretch()
        self.badge = make_label("未连接", "badge")
        self.badge.setFixedHeight(34)
        header.addWidget(self.badge)
        layout.addLayout(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        sidebar = self._build_sidebar()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(285)
        scroll.setWidget(sidebar)
        splitter.addWidget(scroll)
        splitter.addWidget(self._build_monitor())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([300, 880])
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)
        self.setCentralWidget(root)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().showMessage("就绪 · 下拉选择串口后连接")

        shortcut = QAction("发送", self)
        shortcut.setShortcut(QKeySequence("Ctrl+Return"))
        shortcut.triggered.connect(self._request_send)
        self.addAction(shortcut)

    def _build_sidebar(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)
        layout.addWidget(make_label("连接配置", "section"))

        port_row = QHBoxLayout()
        self.port_combo = QComboBox()
        self.port_combo.setEditable(False)
        self.port_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.port_combo.setMinimumContentsLength(10)
        self.port_combo.setToolTip("下拉选择可用串口")
        self.port_combo.setPlaceholderText("请选择串口")
        self.port_combo.setMaxVisibleItems(12)
        self.refresh_button = QPushButton("刷新")
        self.refresh_button.clicked.connect(lambda: self._spawn(self._refresh_ports()))
        port_row.addWidget(self.port_combo, 1)
        port_row.addWidget(self.refresh_button)
        layout.addWidget(make_label("串口", "muted"))
        layout.addLayout(port_row)

        self.baud_combo = QComboBox()
        self.baud_combo.setEditable(True)
        self.baud_combo.addItems([str(rate) for rate in BAUD_RATES])
        self.baud_combo.setCurrentText("115200")
        self.baud_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.baud_combo.lineEdit().setValidator(QIntValidator(1, 2_147_483_647, self))
        self.baud_combo.setToolTip("可选择预设，也可直接输入任意正整数；实际支持取决于驱动")
        layout.addWidget(make_label("波特率 · 支持手动输入", "muted"))
        layout.addWidget(self.baud_combo)

        form = QFormLayout()
        form.setVerticalSpacing(12)
        self.data_bits = make_combo([(str(size), str(size)) for size in (8, 7, 6, 5)])
        self.parity = make_combo(
            [
                ("无 None", "N"),
                ("偶 Even", "E"),
                ("奇 Odd", "O"),
                ("标记 Mark", "M"),
                ("空格 Space", "S"),
            ]
        )
        self.stop_bits = make_combo([("1", "1"), ("1.5", "1.5"), ("2", "2")])
        self.flow_control = make_combo(
            [
                ("无", "none"),
                ("硬件 RTS/CTS", "rtscts"),
                ("软件 XON/XOFF", "xonxoff"),
            ]
        )
        form.addRow("数据位", self.data_bits)
        form.addRow("校验位", self.parity)
        form.addRow("停止位", self.stop_bits)
        form.addRow("流控", self.flow_control)
        layout.addLayout(form)
        self.connect_button = QPushButton("连接串口")
        self.connect_button.setObjectName("primary")
        self.connect_button.setMinimumHeight(42)
        self.connect_button.clicked.connect(lambda: self._spawn(self._toggle_connection()))
        layout.addWidget(self.connect_button)
        self._connection_controls = [
            self.port_combo,
            self.baud_combo,
            self.data_bits,
            self.parity,
            self.stop_bits,
            self.flow_control,
            self.refresh_button,
        ]

        layout.addSpacing(8)
        layout.addWidget(make_label("会话日志", "section"))
        self.recording_checkbox = QCheckBox("记录日志")
        self.recording_checkbox.setToolTip("默认关闭；连接期间也可随时开启或停止，不补录旧数据")
        self.recording_checkbox.toggled.connect(self._request_recording)
        layout.addWidget(self.recording_checkbox)
        hint = make_label("仅开启时记录 TX/RX 原始数据。\n每次开启创建新的 JSONL 文件。", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.recording_status = make_label("未开启记录", "muted")
        layout.addWidget(self.recording_status)
        self.log_label = make_label("尚无日志文件", "muted")
        self.log_label.setWordWrap(True)
        self.log_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.log_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.log_label)
        self.directory_label = make_label(str(self.log_directory), "muted")
        self.directory_label.setWordWrap(True)
        self.directory_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.directory_label.setToolTip(str(self.log_directory))
        layout.addWidget(self.directory_label)
        log_buttons = QHBoxLayout()
        self.choose_directory_button = QPushButton("选择目录")
        self.choose_directory_button.clicked.connect(self._choose_log_directory)
        open_directory = QPushButton("打开目录")
        open_directory.clicked.connect(lambda: self._spawn(self._open_log_directory()))
        log_buttons.addWidget(self.choose_directory_button)
        log_buttons.addWidget(open_directory)
        layout.addLayout(log_buttons)
        layout.addStretch()
        layout.addWidget(make_label("Python + PyQt6 + asyncio", "muted"))
        return card

    def _build_monitor(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(make_label("串口监视器", "section"))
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

        toolbar = QHBoxLayout()
        self.display_mode = make_combo([("文本", "text"), ("HEX", "hex")])
        self.display_mode.setToolTip("接收和发送回显的显示格式；切换不改变原始日志")
        self.display_mode.currentIndexChanged.connect(self._reset_decoders)
        self.encoding_combo = QComboBox()
        self.encoding_combo.addItems(list(ENCODINGS))
        self.encoding_combo.setToolTip("文本接收、发送和日志的解码方式")
        self.encoding_combo.currentTextChanged.connect(self._encoding_changed)
        self.timestamps = QCheckBox("时间戳")
        self.timestamps.setChecked(True)
        self.autoscroll = QCheckBox("滚动")
        self.autoscroll.setChecked(True)
        self.wrap = QCheckBox("换行")
        self.wrap.setChecked(True)
        self.wrap.toggled.connect(self._set_wrap)
        self.pause = QCheckBox("暂停显示")
        self.pause.setToolTip("暂停期间不缓存屏幕内容，已开启的日志记录不受影响")
        self.pause.toggled.connect(self._pause_changed)
        for widget in (self.display_mode, self.encoding_combo):
            toolbar.addWidget(widget)
        toolbar.addStretch()
        clear_button = QPushButton("清屏")
        clear_button.clicked.connect(self._clear_terminal)
        export_button = QPushButton("导出")
        export_button.setToolTip("导出当前屏幕为 TXT；完整原始日志已自动保存")
        export_button.clicked.connect(self._export_view)
        toolbar.addWidget(clear_button)
        toolbar.addWidget(export_button)
        layout.addLayout(toolbar)
        options = QHBoxLayout()
        for widget in (self.timestamps, self.autoscroll, self.wrap, self.pause):
            options.addWidget(widget)
        options.addStretch()
        layout.addLayout(options)

        self.terminal = QPlainTextEdit()
        self.terminal.setObjectName("terminal")
        self.terminal.setReadOnly(True)
        self.terminal.setMaximumBlockCount(10000)
        self.terminal.setUndoRedoEnabled(False)
        self._log_highlighter = LogHighlighter(self.terminal.document())
        self.terminal.setPlaceholderText(
            "等待串口连接…\n\n"
            "1. 选择串口与波特率，然后点击「连接串口」\n"
            "2. 在下方输入内容，使用 Ctrl+Enter 发送\n"
            "3. 如需保存日志，请勾选左侧「记录日志」\n\n"
            "没有设备？请检查驱动、USB 线和设备管理器，然后刷新串口列表。"
        )
        layout.addWidget(self.terminal, 1)

        layout.addWidget(make_label("发送数据", "section"))
        self.send_editor = QPlainTextEdit()
        self.send_editor.setPlaceholderText("输入文本，或在 HEX 模式输入 01 A0 FF …")
        self.send_editor.setMinimumHeight(72)
        self.send_editor.setMaximumHeight(110)
        self.send_editor.setFont(QFont("Consolas", 11))
        layout.addWidget(self.send_editor)
        send_row = QHBoxLayout()
        self.send_mode = make_combo([("文本发送", "text"), ("HEX 发送", "hex")])
        self.line_ending = make_combo(
            [
                ("不追加", "none"),
                ("LF  \\n", "lf"),
                ("CRLF  \\r\\n", "crlf"),
                ("CR  \\r", "cr"),
            ]
        )
        self.line_ending.setCurrentIndex(1)
        self.line_ending.setToolTip("文本和 HEX 模式都会追加所选行结束符")
        self.clear_after_send = QCheckBox("发送后清空")
        self.send_button = QPushButton("发送  Ctrl+Enter")
        self.send_button.setObjectName("primary")
        self.send_button.clicked.connect(self._request_send)
        send_row.addWidget(self.send_mode)
        send_row.addWidget(self.line_ending)
        send_row.addWidget(self.clear_after_send)
        send_row.addStretch()
        send_row.addWidget(self.send_button)
        layout.addLayout(send_row)
        return card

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
            self._report_error(f"内部错误：{error}")

    async def _refresh_ports(self) -> None:
        self.refresh_button.setEnabled(False)
        self.connect_button.setEnabled(False)
        try:
            ports = await self.service.available_ports()
            current = self._selected_port()
            self.port_combo.clear()
            for device, description in ports:
                self.port_combo.addItem(f"{device} — {description}", device)
            if current:
                index = self.port_combo.findData(current)
                if index >= 0:
                    self.port_combo.setCurrentIndex(index)
                else:
                    self.port_combo.addItem(f"{current} — 未检测到", current)
                    self.port_combo.setCurrentIndex(self.port_combo.count() - 1)
            self.statusBar().showMessage(
                f"发现 {len(ports)} 个串口 · 下拉选择设备后连接"
                if ports
                else "未发现串口 · 请连接设备并检查驱动，然后刷新"
            )
        finally:
            self.refresh_button.setEnabled(
                self.service.state == ConnectionState.DISCONNECTED and not self._closing
            )
            self.connect_button.setEnabled(
                self.service.state in (ConnectionState.DISCONNECTED, ConnectionState.CONNECTED)
                and not self._closing
            )

    def _selected_port(self) -> str:
        return self.port_combo.currentData() or ""

    def _config(self) -> SerialConfig:
        try:
            baudrate = int(self.baud_combo.currentText().strip())
        except ValueError as exc:
            raise SerialToolError("请输入有效的整数波特率。") from exc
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
            await self.service.disconnect()
        elif self.service.state == ConnectionState.DISCONNECTED:
            config = self._config()
            self._save_settings()
            await self.service.connect(
                config, self.log_directory, record_logs=self.recording_checkbox.isChecked()
            )

    def _on_state_changed(self, state: str) -> None:
        connected = state == ConnectionState.CONNECTED
        disconnected = state == ConnectionState.DISCONNECTED
        labels = {
            ConnectionState.DISCONNECTED: "未连接",
            ConnectionState.CONNECTING: "连接中…",
            ConnectionState.CONNECTED: "已连接",
            ConnectionState.DISCONNECTING: "断开中…",
        }
        self.badge.setText(labels[state])
        self.badge.setStyleSheet("color: #64d8c5; border-color: #397e72;" if connected else "")
        for control in self._connection_controls:
            control.setEnabled(disconnected and not self._closing)
        self._update_recording_ui()
        self.connect_button.setEnabled((connected or disconnected) and not self._closing)
        self.connect_button.setText("断开连接" if connected else "连接串口")
        self.connect_button.setObjectName("danger" if connected else "primary")
        self.connect_button.style().unpolish(self.connect_button)
        self.connect_button.style().polish(self.connect_button)
        self.send_button.setEnabled(connected and not self._closing)
        if connected:
            self._rx_bytes = self._tx_bytes = self._last_rx = 0
            self._update_counters()
            self._reset_decoders()
            self._append_system(
                f"已连接 {self._selected_port()} @ {self.baud_combo.currentText()} baud"
            )
        elif disconnected:
            if self.display_mode.currentData() == "text" and not self.pause.isChecked():
                for direction, decoder in self._decoders.items():
                    tail = decoder.decode(b"", final=True)
                    if tail:
                        self._append_stream(direction, tail, timestamp())
            self._reset_decoders()
        self.statusBar().showMessage(labels[state])

    def _request_send(self) -> None:
        if self.send_button.isEnabled():
            self.send_button.setEnabled(False)
            self._spawn(self._send())

    async def _send(self) -> None:
        original = self.send_editor.toPlainText()
        try:
            data = encode_payload(
                original,
                self.send_mode.currentData(),
                self.encoding_combo.currentText(),
                self.line_ending.currentData(),
            )
            await self.service.send(data)
            if self.clear_after_send.isChecked() and self.send_editor.toPlainText() == original:
                self.send_editor.clear()
        finally:
            self.send_button.setEnabled(
                self.service.state == ConnectionState.CONNECTED and not self._closing
            )

    def _on_data(self, direction: str, data: bytes, recorded_at: str) -> None:
        if direction == "RX":
            self._rx_bytes += len(data)
        else:
            self._tx_bytes += len(data)
        self._update_counters()
        if self.pause.isChecked():
            return
        if self.display_mode.currentData() == "hex":
            prefix = self._data_prefix(direction, recorded_at)
            color = "#c8dbf5" if direction == "RX" else "#64d8c5"
            self._append_text(prefix + data.hex(" ").upper(), color)
        else:
            text = self._decoders[direction].decode(data)
            if text:
                self._append_stream(direction, self._visible_controls(text), recorded_at)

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
        color = "#c8dbf5" if direction == "RX" else "#64d8c5"
        self._write_display("".join(output), color, start_record=start_record)

    @staticmethod
    def _visible_controls(text: str) -> str:
        return "".join(
            character if character in "\n\t" or ord(character) >= 32 else f"\\x{ord(character):02X}"
            for character in text
        )

    def _append_text(self, text: str, color: str) -> None:
        self._write_display(text, color, start_record=True)
        self._active_text_direction = None

    def _write_display(self, text: str, color: str, *, start_record: bool) -> None:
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
        self._append_text(f"SYS  {message}", "#91a0b8")

    def _on_service_error(self, message: str) -> None:
        logger.error("%s", message)
        self._append_text(f"ERR  {message}", "#ff909d")
        self.statusBar().showMessage(message)

    def _report_error(self, message: str) -> None:
        self._on_service_error(message)
        if not self._closing:
            QMessageBox.warning(self, "操作失败", message)

    def _update_counters(self) -> None:
        self.rx_label.setText(f"RX  {self._rx_bytes:,} B")
        self.tx_label.setText(f"TX  {self._tx_bytes:,} B")

    def _update_rate(self) -> None:
        self.rate_label.setText(f"{self._rx_bytes - self._last_rx:,} B/s")
        self._last_rx = self._rx_bytes

    def _reset_decoders(self) -> None:
        for decoder in self._decoders.values():
            decoder.reset(self.encoding_combo.currentText())
        self._active_text_direction = None

    def _encoding_changed(self, encoding: str) -> None:
        self.service.encoding = encoding
        self._reset_decoders()

    def _set_wrap(self, checked: bool) -> None:
        self.terminal.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth
            if checked
            else QPlainTextEdit.LineWrapMode.NoWrap
        )

    def _pause_changed(self, paused: bool) -> None:
        self._reset_decoders()
        if paused:
            suffix = "日志仍在记录" if self.service.recording else "日志记录未开启"
            self._append_system(f"显示已暂停，{suffix}")
        else:
            self._append_system("显示已恢复")

    def _clear_terminal(self) -> None:
        self.terminal.clear()
        self._reset_decoders()

    def _on_journal_started(self, path: str) -> None:
        self._log_path = Path(path)
        self.log_label.setText(self._log_path.name)
        self.log_label.setToolTip(path)
        self._append_system(f"日志：{path}")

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
        )
        self.recording_checkbox.setEnabled(ready)
        self.choose_directory_button.setEnabled(ready and not self.service.recording)
        if self._recording_pending:
            self.recording_status.setText("正在切换记录…")
        elif self.service.recording:
            self.recording_status.setText("记录中 · TX/RX")
        elif self.recording_checkbox.isChecked():
            self.recording_status.setText("已启用 · 连接后开始记录")
        else:
            self.recording_status.setText("未开启记录")

    def _choose_log_directory(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择日志目录", str(self.log_directory))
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
            raise SerialToolError(f"无法打开目录：{directory}")

    def _export_view(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(
            self, "导出当前显示", "serial_view.txt", "文本文件 (*.txt)"
        )
        if filename:
            self._spawn(self._write_export(Path(filename), self.terminal.toPlainText()))

    async def _write_export(self, path: Path, content: str) -> None:
        await asyncio.to_thread(path.write_text, content, encoding="utf-8")
        self.statusBar().showMessage(f"屏幕内容已导出：{path}")

    def _restore_settings(self) -> None:
        settings = self._settings
        port = settings.value("port", "", type=str)
        if port and "://" not in port:
            self.port_combo.addItem(f"{port} — 上次使用", port)
        self.baud_combo.setCurrentText(settings.value("baudrate", "115200", type=str))
        for key, combo in self._persisted_combos().items():
            stored = settings.value(key, combo.currentData(), type=str)
            index = combo.findData(stored)
            if index >= 0:
                combo.setCurrentIndex(index)
        encoding = settings.value("encoding", "utf-8", type=str)
        if encoding in ENCODINGS:
            self.encoding_combo.setCurrentText(encoding)
        self.log_directory = Path(
            settings.value("log_directory", str(self.log_directory), type=str)
        )
        self.directory_label.setText(str(self.log_directory))
        self.directory_label.setToolTip(str(self.log_directory))
        for key, checkbox in self._persisted_checks().items():
            checkbox.setChecked(settings.value(key, checkbox.isChecked(), type=bool))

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

    def _persisted_checks(self) -> dict[str, QCheckBox]:
        return {
            "timestamps": self.timestamps,
            "autoscroll": self.autoscroll,
            "wrap": self.wrap,
            "clear_after_send": self.clear_after_send,
        }

    def _save_settings(self) -> None:
        settings = self._settings
        settings.setValue("port", self._selected_port())
        settings.setValue("baudrate", self.baud_combo.currentText())
        settings.setValue("encoding", self.encoding_combo.currentText())
        settings.setValue("log_directory", str(self.log_directory))
        for key, combo in self._persisted_combos().items():
            settings.setValue(key, combo.currentData())
        for key, checkbox in self._persisted_checks().items():
            settings.setValue(key, checkbox.isChecked())
        settings.sync()
        if settings.status() != QSettings.Status.NoError:
            raise SerialToolError("无法保存应用设置，请检查当前用户的配置存储权限。")

    def closeEvent(self, event) -> None:
        if self.finished.is_set():
            event.accept()
            return
        event.ignore()
        if not self._closing:
            self._closing = True
            self._rate_timer.stop()
            self.centralWidget().setEnabled(False)
            task = asyncio.create_task(self._finish_close())
            task.add_done_callback(self._task_done)

    async def _finish_close(self) -> None:
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
        await self.service.shutdown()
        try:
            self._save_settings()
        except SerialToolError as exc:
            self._on_service_error(str(exc))
        self.finished.set()
        self.close()
