"""Edit a channel display scale, respecting protocol-owned units and gains."""

from __future__ import annotations

import math

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
)

from serialtool.core.plot.analysis import Scale


def edit_scale(parent, series, source, current_color, update):
    dlg = QDialog(parent)
    dlg.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    dlg.setWindowTitle(f"Display scale · {series.name}")
    form = QFormLayout(dlg)
    scale = series.scale
    side = QComboBox()
    side.addItems(["Left", "Right"])
    side.setCurrentIndex(int(scale.right))
    unit = QLineEdit(scale.unit)
    unit.setMaxLength(16)
    gain = QLineEdit(str(scale.gain))
    offset = QLineEdit(str(scale.offset))
    if source:
        for widget in (unit, gain):
            widget.setReadOnly(True)
            widget.setToolTip("Configured in Protocol → Frame & fields")
    color = QPushButton(scale.color or "Theme default")

    def pick():
        choice = QColorDialog.getColor(QColor(current_color), dlg)
        if choice.isValid():
            color.setText(choice.name())

    color.clicked.connect(pick)
    for label, widget in (
        ("Y axis", side),
        ("Unit", unit),
        ("Gain", gain),
        ("Offset", offset),
        ("Color", color),
    ):
        form.addRow(label, widget)
    form.addRow(QLabel("Displayed value = raw × gain + offset"))
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok
        | QDialogButtonBox.StandardButton.Cancel
        | QDialogButtonBox.StandardButton.Reset
    )
    form.addRow(buttons)

    def reset():
        side.setCurrentIndex(0)
        unit.setText(source.unit if source else "")
        gain.setText(str(source.gain) if source else "1")
        offset.setText("0")
        color.setText("Theme default")

    def apply():
        try:
            g, o = float(gain.text()), float(offset.text())
            if not math.isfinite(g) or not math.isfinite(o):
                raise ValueError
        except ValueError:
            QMessageBox.warning(dlg, "Invalid scale", "Enter finite numbers for gain and offset.")
            return
        update(
            Scale(
                unit.text().strip(),
                g,
                o,
                bool(side.currentIndex()),
                color.text() if color.text().startswith("#") else "",
            ),
        )
        dlg.accept()

    buttons.button(QDialogButtonBox.StandardButton.Reset).clicked.connect(reset)
    buttons.accepted.connect(apply)
    buttons.rejected.connect(dlg.reject)
    dlg.open()
