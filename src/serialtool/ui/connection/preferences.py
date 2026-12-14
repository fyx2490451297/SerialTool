from pathlib import Path

from PyQt6.QtWidgets import (
    QAbstractButton,
    QComboBox,
)

from serialtool.core.models import (
    ENCODINGS,
)


class Preferences:
    """Map controls to project keys. Recording switches deliberately stay transient."""

    def __init__(self, connection, monitor, recording, default_directory):
        self.connection = connection
        self.monitor = monitor
        self.recording = recording
        self.default_log_directory = default_directory
        self._defaults = {k: c.currentData() for k, c in self._persisted_combos().items()}
        self._check_defaults = {k: c.isChecked() for k, c in self._persisted_checks().items()}

    def restore(self, settings):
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
        self.recording.directory = Path(
            settings.value("log_directory", str(self.default_log_directory), type=str)
        )
        self.connection.directory_label.setText(str(self.recording.directory))
        self.connection.directory_label.setToolTip(str(self.recording.directory))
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

    def save(self, settings):
        settings.setValue("port", self.connection._selected_port())
        settings.setValue("baudrate", self.connection.baud_combo.currentText())
        settings.setValue("encoding", self.monitor.encoding_combo.currentText())
        settings.setValue("log_directory", str(self.recording.directory))
        for key, combo in self._persisted_combos().items():
            settings.setValue(key, combo.currentData())
        for key, checkbox in self._persisted_checks().items():
            settings.setValue(key, checkbox.isChecked())
