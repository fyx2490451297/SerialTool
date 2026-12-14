import asyncio
import logging
import time
from collections.abc import Coroutine
from datetime import datetime
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QSettings, QSignalBlocker, QStandardPaths, Qt, QTimer, QUrl
from PyQt6.QtGui import (
    QAction,
    QDesktopServices,
    QKeySequence,
    QResizeEvent,
)
from PyQt6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QWidget,
)

from serialtool.core.models import (
    ENCODINGS,
    ConnectionState,
    SerialToolError,
)
from serialtool.core.plot.analysis import Snapshot, write_csv
from serialtool.core.plot.parser import PlotStreamParser
from serialtool.services.serial_service import SerialService
from serialtool.ui.commands.binding import Transmission
from serialtool.ui.commands.panel import CommandPanel
from serialtool.ui.common.theme import (
    DEFAULT_THEME,
    Theme,
    apply_window_titlebar_theme,
    get_theme,
    load_tinted_icon,
)
from serialtool.ui.common.widgets import (
    make_label,
)
from serialtool.ui.connection.panel import ConnectionPanel
from serialtool.ui.connection.profiles import Profiles
from serialtool.ui.monitor.panel import MonitorPanel
from serialtool.ui.plot.window import PlotWindow
from serialtool.ui.protocol.window import ProtocolWindow

logger = logging.getLogger(__name__)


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
        self._plot_parser = PlotStreamParser()
        self._plot_gap = False
        self._last_host_ms = 0.0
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

        self.connection = ConnectionPanel(self.profiles, self.log_directory)
        self.sidebar = QScrollArea()
        self.sidebar.setWidgetResizable(True)
        self.sidebar.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar.setFixedWidth(306)
        self.sidebar.setWidget(self.connection)
        layout.addWidget(self.sidebar)
        self.monitor = MonitorPanel(self._theme)
        self.monitor.notice.connect(self.statusBar().showMessage)
        self.connection.back_button.clicked.connect(self._toggle_sidebar)
        self.connection.theme_button.clicked.connect(self._toggle_theme)
        self.connection.refresh_button.clicked.connect(lambda: self._spawn(self._refresh_ports()))
        self.connection.connect_button.clicked.connect(
            lambda: self._spawn(self._toggle_connection())
        )
        self.connection.recording_checkbox.toggled.connect(self._request_recording)
        self.connection.raw_checkbox.toggled.connect(self._request_capture)
        self.connection.choose_directory_button.clicked.connect(self._choose_log_directory)
        self.connection.open_directory.clicked.connect(
            lambda: self._spawn(self._open_log_directory())
        )
        self.monitor.sidebar_button.clicked.connect(self._toggle_sidebar)
        self.monitor.protocol_button.clicked.connect(self._open_protocol)
        self.monitor.encoding_combo.currentTextChanged.connect(self._encoding_changed)
        self.monitor.pause.toggled.connect(self._pause_changed)
        self.monitor.plot_button.clicked.connect(self._open_plot_window)
        self.monitor.export_button.clicked.connect(self._export_view)
        self.monitor.terminal.refreshed.connect(self._update_counters)
        self.monitor.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.monitor, 1)
        self.command_panel = CommandPanel(self.profiles, self)
        layout.addWidget(self.command_panel)
        self.command_panel.hide()
        self.monitor.commands.library.toggled.connect(self._fit_layout)
        self.command_panel.close_requested.connect(
            lambda: self.monitor.commands.library.setChecked(False)
        )
        self.tx = Transmission(self)
        self.setCentralWidget(root)
        self.statusBar().setSizeGripEnabled(True)
        self.duration = make_label("", "muted")
        self.statusBar().addPermanentWidget(self.duration)
        self.badge = make_label("", "badge")
        self.statusBar().addPermanentWidget(self.badge)
        self.statusBar().showMessage("Ready · select a port, then connect")

        shortcut = QAction("Send", self)
        shortcut.setShortcut(QKeySequence("Ctrl+Return"))
        shortcut.triggered.connect(self.tx.request_editor)
        self.addAction(shortcut)
        stop = QAction("Stop repeat", self)
        stop.setShortcut(QKeySequence("Esc"))
        stop.triggered.connect(self.tx.stop_repeat)
        self.addAction(stop)
        self.stop_repeat = QPushButton("Stop repeat · Esc")
        self.stop_repeat.setObjectName("danger")
        self.stop_repeat.clicked.connect(self.tx.stop_repeat)
        self.statusBar().addPermanentWidget(self.stop_repeat)
        self.stop_repeat.hide()

    def _toggle_sidebar(self) -> None:
        if (
            self.monitor.commands.library.isChecked()
            and self.width() < 936 + self.command_panel.WIDTH
        ):
            self.monitor.commands.library.setChecked(False)
            self._wide_sidebar = True
            self._narrow_sidebar = True
        elif self.width() < 936:
            self._narrow_sidebar = not self.sidebar.isVisible()
        else:
            self._wide_sidebar = not self.sidebar.isVisible()
        self._fit_layout()

    def _fit_layout(self) -> None:
        narrow = self.width() < 936
        opened = self._narrow_sidebar if narrow else self._wide_sidebar
        commands_open = self.monitor.commands.library.isChecked()
        panel_width = self.command_panel.WIDTH if commands_open else 0
        remaining = self.width() - panel_width
        if commands_open and remaining < 936:
            opened = False
        self.command_panel.setMaximumWidth(
            self.width() if commands_open and remaining < 630 else self.command_panel.WIDTH
        )
        self.command_panel.setVisible(commands_open)
        self.monitor.sidebar_button.setChecked(opened)
        self.sidebar.setVisible(opened)
        self.monitor.setVisible(remaining >= 630 and not (narrow and opened))
        self.connection.back_button.setVisible(narrow)
        self.connection.connection_title.setVisible(not narrow)
        self.sidebar.setFixedWidth(self.width() if narrow and opened else 306)
        width = remaining - (306 if opened and not narrow else 0)
        compact = width < 900
        self.monitor.monitor_title.setVisible(not compact)
        direction = QBoxLayout.Direction
        self.monitor.toolbar.setDirection(
            direction.TopToBottom if compact else direction.LeftToRight
        )
        self.monitor.send_editor.setFixedHeight(68 if self.height() < 650 else 104)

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
        self.monitor.terminal.flush()
        self._theme = get_theme(name)
        self.setStyleSheet(self._theme.stylesheet)
        self.monitor.terminal.apply_theme(self._theme)
        icon_color = self._theme.icon_color
        self.connection.refresh_button.setIcon(load_tinted_icon("refresh.svg", icon_color, 14))
        self.monitor.plot_button.setIcon(load_tinted_icon("plot.svg", icon_color, 14))
        self.monitor.clear_button.setIcon(load_tinted_icon("clear.svg", icon_color, 14))
        self.monitor.export_button.setIcon(load_tinted_icon("export.svg", icon_color, 14))
        self.plot_window.apply_theme(self._theme)
        self.protocol.setStyleSheet(self._theme.stylesheet)
        apply_window_titlebar_theme(self.protocol, self._theme)
        self.monitor.inspector.model.theme = self._theme
        self.monitor.inspector.list.viewport().update()
        self.connection._folder_icon_label.setPixmap(
            load_tinted_icon("folder.svg", self._theme.muted_icon_color, 14).pixmap(14, 14)
        )
        if self._theme.name == "light":
            self.connection.theme_button.setText("Dark")
            self.connection.theme_button.setIcon(load_tinted_icon("moon.svg", icon_color, 14))
        else:
            self.connection.theme_button.setText("Light")
            self.connection.theme_button.setIcon(load_tinted_icon("sun.svg", icon_color, 14))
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
        if self._scanning or self._closing or self.connection.port_combo.view().isVisible():
            return
        self._scanning = True
        if not auto:
            self.connection.refresh_button.setEnabled(False)
        try:
            ports = await self.service.available_ports()
            if self._closing or self.connection.port_combo.view().isVisible():
                return
            if auto and ports == self._ports:
                return
            self._ports = ports
            current = self.connection._selected_port()
            with QSignalBlocker(self.connection.port_combo):
                self.connection.port_combo.clear()
                for device, description in ports:
                    label = f"{device} — {description}"
                    self.connection.port_combo.addItem(label, device)
                    self.connection.port_combo.setItemData(
                        self.connection.port_combo.count() - 1, label, Qt.ItemDataRole.ToolTipRole
                    )
                if current:
                    index = self.connection.port_combo.findData(current)
                    if index < 0:
                        self.connection.port_combo.addItem(f"{current} — not detected", current)
                        index = self.connection.port_combo.count() - 1
                    self.connection.port_combo.setCurrentIndex(index)
            self.connection._port_info()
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
            self.connection.refresh_button.setEnabled(
                self.service.state == ConnectionState.DISCONNECTED and not self._closing
            )

    async def _toggle_connection(self) -> None:
        if self.service.state == ConnectionState.CONNECTED:
            self.tx.stop_repeat()
            await self.service.disconnect()
        elif self.service.state == ConnectionState.DISCONNECTED:
            config = self.connection._config()
            self._save_settings()
            await self.service.connect(
                config,
                self.log_directory,
                record_logs=self.connection.recording_checkbox.isChecked(),
                capture_raw=self.connection.raw_checkbox.isChecked(),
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
        for control in self.connection._connection_controls:
            control.setEnabled(disconnected and not self._closing)
        self._update_recording_ui()
        self.connection.connect_button.setEnabled((connected or disconnected) and not self._closing)
        self.connection.connect_button.setText("Disconnect" if connected else "Connect")
        self.connection.connect_button.setObjectName("danger" if connected else "primary")
        self.connection.connect_button.style().unpolish(self.connection.connect_button)
        self.connection.connect_button.style().polish(self.connection.connect_button)
        self.tx.reset_session()
        self._connected_at = time.monotonic() if connected else None
        self.duration.setText("00:00:00" if connected else "")
        if connected:
            self._narrow_sidebar = False
            self._fit_layout()
            self.protocol.start_session()
            self.plot_window.start_session()
            self._plot_gap = False
            self._rx_bytes = self._tx_bytes = self._last_rx = 0
            self._update_counters()
            self.monitor.terminal.reset_decoders()
            self._plot_parser.reset(self.monitor.encoding_combo.currentText())
            self._append_system(
                f"Connected to {self.connection._selected_port()} @ "
                f"{self.connection.baud_combo.currentText()} baud"
            )
        elif disconnected:
            self.monitor.terminal.finish()
            self.protocol.finish()
            tail_points = self._plot_parser.flush()
            if tail_points and self.plot_window.capturing:
                self.plot_window.append_points(tail_points, self._last_host_ms)
            self.monitor.terminal.flush()
            self._plot_parser.reset(self.monitor.encoding_combo.currentText())
            self.monitor.terminal.reset_decoders()
        self.statusBar().showMessage(labels[state])

    def _open_protocol(self):
        self.monitor.protocol_button.setChecked(self.protocol.active)
        self.protocol.show()
        self.protocol.raise_()
        self.protocol.activateWindow()

    def _apply_protocol(self):
        self.plot_window.save_project(self.profiles)
        self._load_plot_source()

    def _load_plot_source(self):
        cfg = self.protocol.parser.protocol if self.protocol.active else None
        self.monitor.protocol_button.setChecked(self.protocol.active)
        self.monitor.protocol_button.setToolTip(
            "Binary RX active" if cfg else "Configure binary RX"
        )
        self._plot_parser.reset(self.monitor.encoding_combo.currentText())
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
        self.monitor.terminal.feed(direction, data, recorded_at)

    def _append_system(self, message: str) -> None:
        self.monitor.terminal.append_record(f"SYS  {message}", self._theme.sys_color)
        self.monitor.terminal.flush()

    def _on_service_error(self, message: str) -> None:
        logger.error("%s", message)
        self.monitor.terminal.append_record(f"ERR  {message}", self._theme.err_color)
        self.monitor.terminal.flush()
        self.statusBar().showMessage(message)

    def _report_error(self, message: str) -> None:
        self._on_service_error(message)
        if not self._closing:
            dialog = QMessageBox(QMessageBox.Icon.Warning, "Operation failed", message, parent=self)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.open()

    def _update_counters(self) -> None:
        self.monitor.rx_label.setText(f"RX  {self._rx_bytes:,} B")
        self.monitor.tx_label.setText(f"TX  {self._tx_bytes:,} B")

    def _update_rate(self) -> None:
        if self._connected_at is not None:
            elapsed = int(time.monotonic() - self._connected_at)
            hours, seconds = divmod(elapsed, 3600)
            minutes, seconds = divmod(seconds, 60)
            self.duration.setText(f"{hours:02}:{minutes:02}:{seconds:02}")
        self.monitor.rate_label.setText(f"{self._rx_bytes - self._last_rx:,} B/s")
        self._last_rx = self._rx_bytes

    def _encoding_changed(self, encoding: str) -> None:
        self.service.encoding = encoding
        self._plot_parser.reset(encoding, keep_frame=True)
        self.monitor.terminal.reset_decoders()

    async def _write_csv(self, path: Path, basis: str, unit: str, snapshot: Snapshot) -> None:
        await asyncio.to_thread(write_csv, path, basis, unit, snapshot)
        self.statusBar().showMessage(f"Plot exported: {path}", 5000)

    def _open_plot_window(self) -> None:
        self.plot_window.show()
        self.plot_window.raise_()
        self.plot_window.activateWindow()

    def _pause_changed(self, paused: bool) -> None:
        self.monitor.terminal.reset_decoders()
        if paused:
            suffix = (
                "recording continues"
                if self.service.recording or self.service.capturing
                else "recording is off"
            )
            self._append_system(f"Display paused, {suffix}")
        else:
            self._append_system("Display resumed")

    def _on_journal_started(self, path: str) -> None:
        self._log_path = Path(path)
        self.connection.log_label.setText(self._log_path.name)
        self.connection.log_label.setToolTip(path)
        self._append_system(f"Log: {path}")

    def _capture_changed(self, active: bool) -> None:
        if active:
            path = self.service.capture_path
            self.connection.capture_label.setText(path.name)
            self.connection.capture_label.setToolTip(str(path))
            self.connection.capture_label.show()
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
            with QSignalBlocker(self.connection.raw_checkbox):
                self.connection.raw_checkbox.setChecked(self.service.capturing)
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
            with QSignalBlocker(self.connection.recording_checkbox):
                self.connection.recording_checkbox.setChecked(self.service.recording)
            self._recording_pending = False
            self._update_recording_ui()

    def _update_recording_ui(self) -> None:
        ready = (
            self.service.state in (ConnectionState.DISCONNECTED, ConnectionState.CONNECTED)
            and not self._closing
            and not self._recording_pending
            and not self._capture_pending
        )
        self.connection.recording_checkbox.setEnabled(ready)
        self.connection.raw_checkbox.setEnabled(ready)
        self.connection.choose_directory_button.setEnabled(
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
        elif (
            self.connection.recording_checkbox.isChecked()
            or self.connection.raw_checkbox.isChecked()
        ):
            text, bg, fg = "● Ready", self._theme.rec_ready_bg, self._theme.rec_ready_fg
        else:
            text, bg, fg = "● Off", self._theme.rec_off_bg, self._theme.rec_off_fg
        self.connection.recording_status.setText(text)
        self.connection.recording_status.setStyleSheet(f"background: {bg}; color: {fg};")

    def _choose_log_directory(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Choose log folder", str(self.log_directory))
        if path:
            self.log_directory = Path(path)
            self.connection.directory_label.setText(path)
            self.connection.directory_label.setToolTip(path)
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
            self.monitor.terminal.flush()
            self._spawn(self._write_export(Path(filename), self.monitor.terminal.toPlainText()))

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
        self.tx.stop_repeat()
        self.profiles.select(key)
        self.connection.recording_checkbox.setChecked(False)
        self.connection.raw_checkbox.setChecked(False)
        self.monitor.commands.reload()
        self.command_panel.reload()
        self.monitor.send_editor.clear()
        self.monitor.pause.setChecked(False)
        self.monitor._clear_terminal()
        self.monitor.inspector.clear_filters()
        self._rx_bytes = self._tx_bytes = self._last_rx = 0
        self._update_counters()
        self._update_rate()
        self._log_path = None
        self.connection.log_label.setText("No log file yet")
        self.connection.log_label.setToolTip("")
        self.connection.capture_label.hide()
        self.connection.capture_label.setText("")
        self.connection.capture_label.setToolTip("")
        self._plot_parser.reset()
        self._restore_project()
        self._ports = None
        self._spawn(self._refresh_ports())
        self._update_recording_ui()

    def _restore_project(self):
        settings = self.profiles
        self.protocol.load_project(settings)
        self._load_plot_source()
        self.connection.port_combo.clear()
        port = settings.value("port", "", type=str)
        if port and "://" not in port:
            self.connection.port_combo.addItem(f"{port} — last used", port)
            self.connection.port_combo.setCurrentIndex(0)
        self.connection.baud_combo.setCurrentText(settings.value("baudrate", "115200", type=str))
        for key, combo in self._persisted_combos().items():
            stored = settings.value(key, self._defaults[key], type=str)
            index = combo.findData(stored)
            if index >= 0:
                combo.setCurrentIndex(index)
        encoding = settings.value("encoding", "utf-8", type=str)
        if encoding in ENCODINGS:
            self.monitor.encoding_combo.setCurrentText(encoding)
        self.log_directory = Path(
            settings.value("log_directory", str(self.default_log_directory), type=str)
        )
        self.connection.directory_label.setText(str(self.log_directory))
        self.connection.directory_label.setToolTip(str(self.log_directory))
        for key, checkbox in self._persisted_checks().items():
            checkbox.setChecked(settings.value(key, self._check_defaults[key], type=bool))

    def _persisted_combos(self) -> dict[str, QComboBox]:
        return {
            "bytesize": self.connection.data_bits,
            "parity": self.connection.parity,
            "stopbits": self.connection.stop_bits,
            "flow_control": self.connection.flow_control,
            "display_mode": self.monitor.display_mode,
            "send_mode": self.monitor.send_mode,
            "line_ending": self.monitor.line_ending,
        }

    def _persisted_checks(self) -> dict[str, QAbstractButton]:
        return {
            "timestamps": self.monitor.timestamps,
            "autoscroll": self.monitor.autoscroll,
            "wrap": self.monitor.wrap,
            "clear_after_send": self.monitor.clear_after_send,
        }

    def _save_settings(self) -> None:
        settings = self._settings
        settings.setValue("theme", self._theme.name)
        settings.setValue("geometry", self.saveGeometry())
        settings.setValue("sidebar", self._wide_sidebar)
        settings = self.profiles
        self.plot_window.save_project(settings)
        settings.setValue("port", self.connection._selected_port())
        settings.setValue("baudrate", self.connection.baud_combo.currentText())
        settings.setValue("encoding", self.monitor.encoding_combo.currentText())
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
            self.tx.stop_repeat()
            self.monitor.inspector.close()
            self.protocol.close()
            self.plot_window.force_close()
            self.centralWidget().setEnabled(False)
            task = asyncio.create_task(self._finish_close())
            task.add_done_callback(self._task_done)

    async def _finish_close(self) -> None:
        if self._tasks:
            await asyncio.gather(*tuple(self._tasks), return_exceptions=True)
        await self.service.shutdown()
        self.monitor.terminal.flush()
        try:
            self._save_settings()
        except SerialToolError as exc:
            self._on_service_error(str(exc))
        self.finished.set()
        self.close()
