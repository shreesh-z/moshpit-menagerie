"""A splitter whose handles are a 1 px line with a wide grab area that lights up on hover.

QSS cannot give a handle a thin visible line inside a wide hit area *and* a working hover
state, so the handle paints itself from the active palette.  The line sits on the boundary
between two panels (for example between the media bin and the player).
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QEnterEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QSplitter, QSplitterHandle

from moshpit_menagerie.gui.theme import active_palette

HANDLE_WIDTH = 9


class ThinSplitterHandle(QSplitterHandle):
    """Paints the line; accent while hovered or dragged."""

    def __init__(self, orientation: Qt.Orientation, parent: QSplitter) -> None:
        super().__init__(orientation, parent)
        self._hover = False
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802 (Qt API)
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt API)
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 (Qt API)
        pal = active_palette()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(pal.bg))
        lit = self._hover
        colour = QColor(pal.accent if lit else pal.border)
        if self.orientation() == Qt.Orientation.Horizontal:  # panels side by side: vertical line
            x = self.width() // 2
            painter.fillRect(x, 0, 1 if not lit else 2, self.height(), colour)
        else:
            y = self.height() // 2
            painter.fillRect(0, y, self.width(), 1 if not lit else 2, colour)
        painter.end()


class ThinSplitter(QSplitter):
    """A :class:`QSplitter` that uses :class:`ThinSplitterHandle`."""

    def __init__(self, orientation: Qt.Orientation) -> None:
        super().__init__(orientation)
        self.setHandleWidth(HANDLE_WIDTH)

    def createHandle(self) -> QSplitterHandle:  # noqa: N802 (Qt API)
        return ThinSplitterHandle(self.orientation(), self)
