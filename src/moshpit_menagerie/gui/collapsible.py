"""A titled section whose body can be folded away (used for the Output settings)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QToolButton, QVBoxLayout, QWidget

from moshpit_menagerie.gui.icons import set_icon


class CollapsibleSection(QWidget):
    """A header button that shows or hides ``body``; the state lives as long as the widget."""

    toggled = Signal(bool)  # True = expanded

    def __init__(self, title: str, body: QWidget, *, expanded: bool = True) -> None:
        super().__init__()
        self.body = body
        self.header = QToolButton()
        self.header.setObjectName("sectionHeader")
        self.header.setText(title)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setCheckable(True)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.setAccessibleName(f"{title} section")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.header)
        layout.addWidget(body)
        self.header.toggled.connect(self._apply)
        self.header.setChecked(expanded)
        self._apply(expanded)

    def expanded(self) -> bool:
        return self.header.isChecked()

    def set_expanded(self, value: bool) -> None:
        self.header.setChecked(value)

    def _apply(self, value: bool) -> None:
        set_icon(self.header, "chevron-down" if value else "chevron-right")
        self.body.setVisible(value)
        self.toggled.emit(value)
