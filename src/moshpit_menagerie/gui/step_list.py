"""The recipe's step list: compact two-line rows, drag to reorder, context menu.

A row shows the step number, the mode's display name, a muted summary of the parameters that
differ from their defaults, and a badge when the step is limited to regions.  The list is as
tall as its rows (the panel scrolls as one region, so there is no scrollbar inside it).
Reordering by drag is reported as a permutation (:attr:`StepList.reordered`) and the window
applies it to its own step list, so this widget never owns the data.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import (
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QFontDatabase, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QWidget,
)

from moshpit_menagerie.gui.theme import active_palette

ROW_HEIGHT = 52
NAME_ROLE = Qt.ItemDataRole.UserRole
SUMMARY_ROLE = Qt.ItemDataRole.UserRole + 1
REGIONS_ROLE = Qt.ItemDataRole.UserRole + 2
ORIGINAL_ROLE = Qt.ItemDataRole.UserRole + 3  # index in the window's list before a drag


@dataclass(frozen=True)
class StepRow:
    """What one row shows."""

    name: str
    summary: str
    regions: int = 0


class StepDelegate(QStyledItemDelegate):
    """Paints a row from the active palette."""

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), ROW_HEIGHT)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        pal = active_palette()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        rect = QRectF(option.rect).adjusted(2, 2, -2, -2)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if selected:
            painter.setBrush(QColor(pal.accent))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, pal.radius, pal.radius)
        elif hovered:
            painter.setBrush(QColor(pal.hover))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, pal.radius, pal.radius)
        main = QColor(pal.accent_text if selected else pal.text)
        muted = QColor(pal.accent_text if selected else pal.text_muted)
        base = option.font
        left = int(rect.left()) + 10

        number_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        number_font.setPointSizeF(base.pointSizeF())
        painter.setFont(number_font)
        painter.setPen(muted)
        number_rect = QRect(left, int(rect.top()), 28, int(rect.height()))
        painter.drawText(number_rect, Qt.AlignmentFlag.AlignVCenter, f"{index.row() + 1}")

        text_left = left + 32
        regions = int(index.data(REGIONS_ROLE) or 0)
        badge_w = 0
        if regions:
            badge = f"{regions} region{'s' if regions != 1 else ''}"
            small = QFont(base)
            small.setPointSizeF(base.pointSizeF() - 1.5)
            painter.setFont(small)
            badge_w = painter.fontMetrics().horizontalAdvance(badge) + 16
            chip = QRectF(rect.right() - badge_w - 8, rect.center().y() - 11, badge_w, 22)
            painter.setPen(QPen(muted, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(chip, 11, 11)
            painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, badge)
        text_right = int(rect.right()) - 8 - (badge_w + 8 if badge_w else 0)

        bold = QFont(base)
        bold.setBold(True)
        painter.setFont(bold)
        painter.setPen(main)
        name_rect = QRect(text_left, int(rect.top()) + 5, text_right - text_left, 22)
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignVCenter, str(index.data(NAME_ROLE)))
        small = QFont(base)
        small.setPointSizeF(base.pointSizeF() - 1.5)
        painter.setFont(small)
        painter.setPen(muted)
        summary = painter.fontMetrics().elidedText(
            str(index.data(SUMMARY_ROLE)), Qt.TextElideMode.ElideRight, text_right - text_left
        )
        summary_rect = QRect(text_left, int(rect.top()) + 26, text_right - text_left, 20)
        painter.drawText(summary_rect, Qt.AlignmentFlag.AlignVCenter, summary)
        painter.restore()


class StepList(QListWidget):
    """See the module docstring."""

    reordered = Signal(list)  # new order as indices into the previous order
    removeRequested = Signal()
    duplicateRequested = Signal()
    moveRequested = Signal(int)  # -1 up, +1 down
    resetRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setItemDelegate(StepDelegate(self))
        self.setMouseTracking(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.model().rowsMoved.connect(lambda *_a: QTimer.singleShot(0, self._moved))
        self.setAccessibleName("Recipe steps")
        self._fit()

    def set_rows(self, rows: list[StepRow]) -> None:
        """Replace the rows (no signals) and size the list to them."""
        self.blockSignals(True)
        self.clear()
        for i, row in enumerate(rows):
            item = QListWidgetItem()
            item.setData(NAME_ROLE, row.name)
            item.setData(SUMMARY_ROLE, row.summary)
            item.setData(REGIONS_ROLE, row.regions)
            item.setData(ORIGINAL_ROLE, i)
            item.setToolTip(f"{row.name}: {row.summary}")
            item.setSizeHint(QSize(100, ROW_HEIGHT))
            self.addItem(item)
        self.blockSignals(False)
        self._fit()

    def update_rows(self, rows: list[StepRow]) -> None:
        """Refresh the text of existing rows in place (keeps selection and scroll)."""
        if len(rows) != self.count():
            self.set_rows(rows)
            return
        for i, row in enumerate(rows):
            item = self.item(i)
            item.setData(NAME_ROLE, row.name)
            item.setData(SUMMARY_ROLE, row.summary)
            item.setData(REGIONS_ROLE, row.regions)
            item.setToolTip(f"{row.name}: {row.summary}")
        self.viewport().update()

    def _fit(self) -> None:
        self.setFixedHeight(max(self.count(), 1) * ROW_HEIGHT + 2 * self.frameWidth() + 4)

    def _moved(self) -> None:
        order = [int(self.item(i).data(ORIGINAL_ROLE)) for i in range(self.count())]
        if order != sorted(order):
            self.reordered.emit(order)

    # -------------------------------------------------------------------- input

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt API)
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.currentRow() >= 0:
            self.removeRequested.emit()
            return
        super().keyPressEvent(event)

    def _context_menu(self, pos: QPoint) -> None:
        item = self.itemAt(pos)
        if item is None:
            return
        self.setCurrentItem(item)
        row = self.row(item)
        menu = QMenu(self)
        menu.addAction("Duplicate", self.duplicateRequested.emit)
        up = menu.addAction("Move up", lambda: self.moveRequested.emit(-1))
        up.setEnabled(row > 0)
        down = menu.addAction("Move down", lambda: self.moveRequested.emit(1))
        down.setEnabled(row < self.count() - 1)
        menu.addAction("Reset parameters", self.resetRequested.emit)
        menu.addSeparator()
        menu.addAction("Remove", self.removeRequested.emit)
        menu.exec(self.viewport().mapToGlobal(pos))
