"""The Partner clip picker at the top of the recipe: a combo box that accepts dropped videos.

Steps that need a second clip (cross mosh, the transfers, flow warp...) read it from here.  While
a step still lacks its partner the box is *accented* (``needed`` property, styled in the QSS) and
a line says which steps are waiting, so a new user sees where the second clip goes.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import QComboBox, QFrame, QLabel, QVBoxLayout


class PartnerPicker(QFrame):
    """A framed combo box (``combo``) plus a hint line; dropping video files emits
    :attr:`filesDropped`."""

    filesDropped = Signal(list)  # list[Path]

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("partnerPicker")
        self.setAcceptDrops(True)
        title = QLabel("Partner clip")
        title.setObjectName("section")
        self.combo = QComboBox()
        self.combo.setToolTip(
            "A second clip for the effects that need one (cross mosh, transfers, flow warp).\n"
            "Choose one from the media bin, or drop a video here. It is filled into every "
            "effect that needs it."
        )
        self.combo.setAccessibleName("Partner clip")
        self.hint = QLabel("")
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)
        self.hint.setVisible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        layout.addWidget(title)
        layout.addWidget(self.combo)
        layout.addWidget(self.hint)
        self.setProperty("needed", False)

    def set_needed(self, waiting: list[str]) -> None:
        """Accent the box and name the effects waiting for a partner (empty list: calm)."""
        needed = bool(waiting)
        self.hint.setVisible(needed)
        if needed:
            self.hint.setText(
                f"{', '.join(dict.fromkeys(waiting))} needs a second clip: "
                "pick one here or drop a video on this box."
            )
        if self.property("needed") != needed:
            self.setProperty("needed", needed)
            self.style().unpolish(self)
            self.style().polish(self)

    # ------------------------------------------------------------------ drag & drop

    @staticmethod
    def _paths(event: QDragEnterEvent | QDragMoveEvent | QDropEvent) -> list[Path]:
        return [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 (Qt API)
        if self._paths(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802 (Qt API)
        if self._paths(event):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 (Qt API)
        paths = self._paths(event)
        if paths:
            event.acceptProposedAction()
            self.filesDropped.emit(paths)
        else:
            event.ignore()
