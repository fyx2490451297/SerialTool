import asyncio
import logging
from pathlib import Path

from PyQt6.QtCore import QSettings, QSize, QStandardPaths, Qt
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import QMainWindow, QMessageBox

from serialtool.controllers.project import ProjectController
from serialtool.controllers.reception import ReceptionController
from serialtool.controllers.recording import RecordingController
from serialtool.controllers.tasks import Tasks
from serialtool.controllers.transmission import TransmissionController
from serialtool.core.models import ConnectionState, SerialToolError
from serialtool.services.serial_service import SerialService
from serialtool.services.settings_service import ProjectSettings
from serialtool.ui.commands.binding import SendBinding
from serialtool.ui.common.theme import (
    DEFAULT_THEME,
    Theme,
    apply_window_titlebar_theme,
    get_theme,
)
from serialtool.ui.connection.binding import ConnectionBinding
from serialtool.ui.connection.preferences import Preferences
from serialtool.ui.connection.profiles import Profiles
from serialtool.ui.logging.binding import RecordingBinding
from serialtool.ui.monitor.exports import Exports
from serialtool.ui.monitor.status import SessionStatus
from serialtool.ui.plot.window import PlotWindow
from serialtool.ui.protocol.window import ProtocolWindow
from serialtool.ui.workspace import Workspace

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    DEFAULT_SIZE = QSize(1220, 820)
    MINIMUM_SIZE = QSize(1220, 720)

    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self.setWindowTitle("SerialTool")
        self.resize(self.DEFAULT_SIZE)
        self.setMinimumSize(self.MINIMUM_SIZE)
        self._watch_screen = False
        self._theme: Theme = get_theme(DEFAULT_THEME)
        self.finished = asyncio.Event()
        self._closing = False
        self.tasks = Tasks(lambda message: self._report_error(message))
        self._settings = settings if settings is not None else QSettings("SerialTool", "SerialTool")
        data_directory = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppLocalDataLocation
        )
        self.default_log_directory = Path(data_directory) / "logs"
        self.service = SerialService(self)
        self.plot_window = PlotWindow(self._theme, self)
        self.rx = ReceptionController(lambda: self.plot_window.capturing)
        self.rx.points.connect(self.plot_window.append_points)
        self.rx.boundary.connect(self.plot_window.capture_boundary)
        self.protocol = ProtocolWindow(self, self.rx.protocol)
        self.protocol.applied.connect(self._apply_protocol)
        self.settings = ProjectSettings(self._settings)
        self.projects = ProjectController(self.settings, self.service)
        self.recording = RecordingController(
            self.service, self.tasks.spawn, self.default_log_directory
        )
        self.profiles = Profiles(self.settings)
        self.profiles.requested.connect(self._switch_project)
        self._build_ui()
        self.logs = RecordingBinding(
            self.recording,
            self.connection,
            self._theme,
            self.tasks.spawn,
            self._save_settings,
            self._append_system,
            self._report_error,
        )
        self.preferences = Preferences(
            self.connection, self.monitor, self.recording, self.default_log_directory
        )
        self._restore_settings()
        self._apply_theme(self._theme.name)
        self.service.state_changed.connect(self._on_state_changed)
        self.service.data_received.connect(self.rx.feed)
        self.rx.display.connect(self.monitor.terminal.feed)
        self.service.rx_backlog.connect(
            lambda size: self._append_system(f"RX backlog: {size:,} bytes waiting in driver")
        )
        self.service.error_occurred.connect(self._on_service_error)
        self._on_state_changed(ConnectionState.DISCONNECTED)

    def _build_ui(self) -> None:
        self.workspace = Workspace(
            self.profiles, self.recording.directory, self.settings, self._theme
        )
        self.setCentralWidget(self.workspace)
        self.monitor = self.workspace.monitor
        self.connection = self.workspace.connection
        self.command_panel = self.workspace.command_panel
        self.connection.theme_button.clicked.connect(self._toggle_theme)
        self.monitor.protocol_button.clicked.connect(self._open_protocol)
        self.monitor.encoding_combo.currentTextChanged.connect(self._encoding_changed)
        self.monitor.pause.toggled.connect(self._pause_changed)
        self.monitor.plot_button.clicked.connect(self._open_plot_window)
        self.tx = TransmissionController(self.service, self.tasks.spawn)
        self.status = SessionStatus(self.monitor, self.rx, self.tx, self._theme)
        self.setStatusBar(self.status)
        self.monitor.notice.connect(self.status.showMessage)
        self.exports = Exports(
            self.monitor, self.plot_window, self.tasks, self.statusBar().showMessage
        )
        self.link = ConnectionBinding(
            self.connection,
            self.service,
            self.tx,
            self.recording,
            self.tasks,
            self._save_settings,
            self.statusBar().showMessage,
        )
        self.sender = SendBinding(
            self.tx,
            self.monitor,
            self.command_panel,
            self.status.stop_repeat,
            self.connection.selected_port,
            lambda msg: self._report_error(msg),
        )
        shortcut = QAction("Send", self)
        shortcut.setShortcut(QKeySequence("Ctrl+Return"))
        shortcut.triggered.connect(self.sender.request_editor)
        self.addAction(shortcut)
        stop = QAction("Stop repeat", self)
        stop.setShortcut(QKeySequence("Esc"))
        stop.triggered.connect(self.tx.stop_repeat)
        self.addAction(stop)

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
        self.workspace.apply_theme(self._theme)
        self.plot_window.apply_theme(self._theme)
        self.protocol.apply_theme(self._theme)
        self.status.apply_theme(self._theme, self.service.state)
        self.logs.apply_theme(self._theme)
        apply_window_titlebar_theme(self, self._theme)

    def _fit_screen(self) -> None:
        if not self.windowHandle() or not self.screen():
            return
        area = self.screen().availableGeometry()
        self._fit_available_area(area, self.windowHandle().frameMargins())

    def _fit_available_area(self, area, margins):
        # Fit the client area even when scaling leaves less room than the normal minimum.
        available = area.marginsRemoved(margins).size()
        if available.isEmpty():
            return
        self.setMinimumSize(self.MINIMUM_SIZE.boundedTo(available))
        if self.isMaximized() or self.isMinimized() or area.contains(self.frameGeometry()):
            return
        self.resize(self.size().boundedTo(available))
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

    def _on_state_changed(self, state: str) -> None:
        connected = state == ConnectionState.CONNECTED
        disconnected = state == ConnectionState.DISCONNECTED
        self.link.apply_state(connected, disconnected)
        self.logs.refresh()
        self.tx.reset_session()
        if connected:
            self.workspace.show_monitor()
            self.rx.start_session(self.monitor.encoding_combo.currentText())
            self.plot_window.start_session()
            self.status.update_counters()
            self.monitor.terminal.reset_decoders()
            self._append_system(
                f"Connected to {self.connection.selected_port()} @ "
                f"{self.connection.baud_combo.currentText()} baud"
            )
        elif disconnected:
            self.monitor.terminal.finish()
            self.rx.finish(self.monitor.encoding_combo.currentText())
            self.monitor.terminal.flush()
            self.monitor.terminal.reset_decoders()
        self.status.set_state(state)

    def _open_protocol(self):
        self.monitor.protocol_button.setChecked(self.rx.protocol.active)
        self.protocol.show()
        self.protocol.raise_()
        self.protocol.activateWindow()

    def _apply_protocol(self):
        self.plot_window.save_project(self.settings)
        self._load_plot_source()

    def _load_plot_source(self):
        cfg = self.rx.protocol.parser.protocol if self.rx.protocol.active else None
        self.monitor.protocol_button.setChecked(self.rx.protocol.active)
        self.monitor.protocol_button.setToolTip(
            "Binary RX active" if cfg else "Configure binary RX"
        )
        self.rx.reset_source(self.monitor.encoding_combo.currentText())
        self.plot_window.load_project(self.settings, cfg)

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

    def _encoding_changed(self, encoding: str) -> None:
        self.service.encoding = encoding
        self.rx.change_encoding(encoding)
        self.monitor.terminal.reset_decoders()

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

    def _restore_settings(self) -> None:
        settings = self._settings
        self._theme = get_theme(settings.value("theme", DEFAULT_THEME, type=str))
        if settings.contains("geometry"):
            self.restoreGeometry(settings.value("geometry"))

        self.workspace.wide_sidebar = settings.value("sidebar", True, type=bool)
        self.workspace.fit_layout()
        self._restore_project()

    def _switch_project(self, key: str) -> None:
        try:
            changed = not self._closing and self.projects.switch(key, self._save_settings)
        except SerialToolError as exc:
            self._report_error(str(exc))
            return
        finally:
            self.profiles.refresh()
        if not changed:
            return
        self.tx.stop_repeat()
        self.logs.reset()
        self.monitor.commands.reload()
        self.command_panel.reload()
        self.monitor.send_editor.clear()
        self.monitor.pause.setChecked(False)
        self.monitor.clear_terminal()
        self.monitor.inspector.clear_filters()
        self.rx.reset_counts()
        self.status.update_counters()
        self.status.update_rate()
        self._restore_project()
        self.link.reload()
        self.logs.refresh()

    def _restore_project(self):
        settings = self.settings
        self.protocol.load_project(settings)
        self._load_plot_source()
        self.preferences.restore(settings)

    def _save_settings(self) -> None:
        settings = self._settings
        settings.setValue("theme", self._theme.name)
        settings.setValue("geometry", self.saveGeometry())
        settings.setValue("sidebar", self.workspace.wide_sidebar)
        settings = self.settings
        self.plot_window.save_project(settings)
        self.preferences.save(settings)
        settings.check_saved()

    def closeEvent(self, event) -> None:
        if self.finished.is_set():
            event.accept()
            return
        event.ignore()
        if not self._closing:
            self._closing = True
            self.tasks.closing = True
            self.status.stop()
            self.link.stop()
            self.recording.closed = True
            self.tx.close()
            self.monitor.inspector.close()
            self.protocol.close()
            self.plot_window.force_close()
            self.centralWidget().setEnabled(False)
            task = asyncio.create_task(self._finish_close())
            task.add_done_callback(self.tasks.done)

    async def _finish_close(self) -> None:
        await self.tasks.drain()
        await self.service.shutdown()
        self.monitor.terminal.flush()
        try:
            self._save_settings()
        except SerialToolError as exc:
            self._on_service_error(str(exc))
        self.finished.set()
        self.close()
