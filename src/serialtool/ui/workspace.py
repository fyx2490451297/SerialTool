from PyQt6.QtGui import QResizeEvent
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QSizePolicy,
    QWidget,
)

from serialtool.ui.commands.panel import CommandPanel
from serialtool.ui.common.theme import load_tinted_icon
from serialtool.ui.connection.panel import ConnectionPanel
from serialtool.ui.monitor.panel import MonitorPanel


class Workspace(QWidget):
    """Own the three panels and choose a layout that fits the available width."""

    def __init__(self, profiles, directory, settings, theme):
        super().__init__()
        self._narrow_sidebar = False
        self.wide_sidebar = True
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.connection = ConnectionPanel(profiles, directory)
        self.sidebar = QScrollArea()
        self.sidebar.setWidgetResizable(True)
        self.sidebar.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar.setFixedWidth(306)
        self.sidebar.setWidget(self.connection)
        layout.addWidget(self.sidebar)
        self.monitor = MonitorPanel(theme)
        self.monitor.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.monitor, 1)
        self.command_panel = CommandPanel(settings, self)
        layout.addWidget(self.command_panel)
        self.command_panel.hide()
        self.monitor.commands.library.toggled.connect(self.fit_layout)
        self.command_panel.close_requested.connect(
            lambda: self.monitor.commands.library.setChecked(False)
        )
        self.connection.back_button.clicked.connect(self._toggle_sidebar)
        self.monitor.sidebar_button.clicked.connect(self._toggle_sidebar)

    def show_monitor(self):
        self._narrow_sidebar = False
        self.fit_layout()

    def apply_theme(self, theme):
        self.monitor.terminal.apply_theme(theme)
        icon_color = theme.icon_color
        self.monitor.sidebar_button.setIcon(load_tinted_icon("sidebar.svg", icon_color, 16))
        self.connection.refresh_button.setIcon(load_tinted_icon("refresh.svg", icon_color, 14))
        self.monitor.plot_button.setIcon(load_tinted_icon("plot.svg", icon_color, 14))
        self.monitor.clear_button.setIcon(load_tinted_icon("clear.svg", icon_color, 14))
        self.monitor.export_button.setIcon(load_tinted_icon("export.svg", icon_color, 14))
        self.monitor.inspector.model.theme = theme
        self.monitor.inspector.list.viewport().update()
        self.connection.folder_icon_label.setPixmap(
            load_tinted_icon("folder.svg", theme.muted_icon_color, 14).pixmap(14, 14)
        )
        if theme.name == "light":
            self.connection.theme_button.setText("Dark")
            self.connection.theme_button.setIcon(load_tinted_icon("moon.svg", icon_color, 14))
        else:
            self.connection.theme_button.setText("Light")
            self.connection.theme_button.setIcon(load_tinted_icon("sun.svg", icon_color, 14))

    def _toggle_sidebar(self) -> None:
        if self.width() < 936:
            self._narrow_sidebar = not self.sidebar.isVisible()
        else:
            self.wide_sidebar = not self.sidebar.isVisible()
        self.fit_layout()

    def fit_layout(self) -> None:
        narrow = self.width() < 936
        opened = self._narrow_sidebar if narrow else self.wide_sidebar
        commands_open = self.monitor.commands.library.isChecked()
        # Connection follows its own preference, independent of Commands.
        sidebar_width = 306 if opened and not narrow else 0
        available = self.width() - sidebar_width
        self.command_panel.setVisible(commands_open and not (narrow and opened))
        self.monitor.sidebar_button.setChecked(opened)
        self.sidebar.setVisible(opened)
        self.monitor.setVisible(not (narrow and opened))
        self.connection.back_button.setVisible(narrow)
        self.connection.connection_title.setVisible(not narrow)
        self.sidebar.setFixedWidth(self.width() if narrow and opened else 306)
        width = available - (self.command_panel.WIDTH if commands_open else 0)
        self.monitor.fit_controls(width, self.height())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, "monitor"):
            if event.size().width() < 936 and event.oldSize().width() >= 936:
                self._narrow_sidebar = False
            self.fit_layout()
