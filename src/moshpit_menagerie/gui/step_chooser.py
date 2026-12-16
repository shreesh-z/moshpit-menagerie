"""The "Add mosh effect" popup: a search box over the modes, grouped by category.

Each row shows the mode's display name and the one-line "what it looks like" text from its
docstring.  Modes whose family cannot run here (vector and transfer modes need ffedit) are
listed but disabled, with a tooltip that says why, so the user learns what is missing.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QRect,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.gui.naming import display_name, list_position, looks_like
from moshpit_menagerie.gui.theme import active_palette
from moshpit_menagerie.modes.base import all_modes

CATEGORIES = ("classic", "vector", "transfer")
KEY_ROLE = Qt.ItemDataRole.UserRole
DESC_ROLE = Qt.ItemDataRole.UserRole + 1
HEADER_ROLE = Qt.ItemDataRole.UserRole + 2
NEEDS_FFEDIT = "Needs ffglitch's ffedit: set the ffglitch folder in Settings."


def name_rank(needle: str, mode_name: str) -> int | None:
    """How well ``needle`` matches a mode name: 0 prefix, 1 word prefix, 2 substring, None no."""
    name = mode_name.replace("_", " ")
    if not needle or name.startswith(needle):
        return 0
    if any(word.startswith(needle) for word in name.split()):
        return 1
    return 2 if needle in name else None


class ChooserDelegate(QStyledItemDelegate):
    """Group headers, and two-line mode rows (bold name, muted description)."""

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:  # noqa: N802
        return QSize(option.rect.width(), 36 if index.data(HEADER_ROLE) else 56)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        pal = active_palette()
        rect = option.rect.adjusted(4, 1, -4, -1)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(option.font)
        if index.data(HEADER_ROLE):
            if index.row() > 0:  # a line separates this group from the one above
                painter.setPen(QColor(pal.border_strong))
                painter.drawLine(option.rect.left() + 8, option.rect.top() + 4,
                                 option.rect.right() - 8, option.rect.top() + 4)  # fmt: skip
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(pal.accent_alt))
            painter.drawText(
                rect.adjusted(8, 10, 0, 0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                str(index.data(Qt.ItemDataRole.DisplayRole)).upper(),
            )
            painter.restore()
            return
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        selected = bool(option.state & QStyle.StateFlag.State_Selected) and enabled
        if selected:
            painter.setBrush(QColor(pal.accent))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, pal.radius, pal.radius)
        elif enabled and option.state & QStyle.StateFlag.State_MouseOver:
            painter.setBrush(QColor(pal.hover))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, pal.radius, pal.radius)
        main = pal.accent_text if selected else (pal.text if enabled else pal.text_disabled)
        muted = pal.accent_text if selected else (pal.text_muted if enabled else pal.text_disabled)
        inner = rect.adjusted(10, 0, -10, 0)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(main))
        painter.drawText(
            QRect(inner.left(), inner.top() + 5, inner.width(), 22),
            Qt.AlignmentFlag.AlignVCenter,
            str(index.data(Qt.ItemDataRole.DisplayRole)),
        )
        font.setBold(False)
        font.setPointSizeF(font.pointSizeF() - 1.5)
        painter.setFont(font)
        painter.setPen(QColor(muted))
        text = painter.fontMetrics().elidedText(
            str(index.data(DESC_ROLE)), Qt.TextElideMode.ElideRight, inner.width()
        )
        painter.drawText(
            QRect(inner.left(), inner.top() + 27, inner.width(), 20),
            Qt.AlignmentFlag.AlignVCenter,
            text,
        )
        painter.restore()


class StepChooser(QFrame):
    """A popup with a search field and the grouped mode list; emits :attr:`chosen`."""

    chosen = Signal(str)

    def __init__(
        self, usable: Callable[[], tuple[str, ...]], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("chooser")
        self._usable = usable
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search modes...")
        self.search.setClearButtonEnabled(True)
        self.list = QListWidget()
        self.list.setItemDelegate(ChooserDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.search)
        layout.addWidget(self.list, 1)
        self.search.textChanged.connect(self._filter)
        self.list.itemClicked.connect(lambda _i: self._choose())
        self.list.itemActivated.connect(lambda _i: self._choose())
        self.search.installEventFilter(self)

    # ------------------------------------------------------------------ content

    def populate(self) -> None:
        """(Re)build the rows for the current search text; called whenever the popup opens
        (ffedit may have appeared since)."""
        self._rebuild(self.search.text())

    def _filter(self, text: str) -> None:
        self._rebuild(text)

    def _rebuild(self, text: str) -> None:
        """List the modes whose *name* matches ``text``, best matches first in each group.

        Only names are searched (the description used to match too, so "vi" listed "inertia"
        above "viscous" because its description contained "vi"): names that start with the text
        come first, then names with a word starting with it, then names that merely contain it.
        """
        needle = " ".join(text.lower().replace("_", " ").split())
        usable = self._usable()
        self.list.clear()
        for category in CATEGORIES:
            ranked = []
            for mode in all_modes():
                rank = (
                    name_rank(needle, display_name(mode.name).lower())
                    if mode.category == category
                    else None
                )
                if rank is not None:
                    ranked.append((rank, mode))
            if not ranked:
                continue
            ranked.sort(key=lambda pair: (pair[0], list_position(pair[1].name)))
            header = QListWidgetItem(category.capitalize())
            header.setData(HEADER_ROLE, True)
            header.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(header)
            for _rank, mode in ranked:
                item = QListWidgetItem(display_name(mode.name))
                item.setData(KEY_ROLE, mode.name)
                item.setData(DESC_ROLE, looks_like(mode))
                item.setToolTip(looks_like(mode))
                if category not in usable:
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                    item.setToolTip(NEEDS_FFEDIT)
                self.list.addItem(item)
        self._select_first()

    def _select_first(self) -> None:
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                self.list.setCurrentItem(item)
                return
        self.list.setCurrentRow(-1)

    def visible_modes(self) -> list[str]:
        """Mode names currently listed (after filtering), in order."""
        return [
            str(self.list.item(i).data(KEY_ROLE))
            for i in range(self.list.count())
            if self.list.item(i).data(KEY_ROLE)
        ]

    # ------------------------------------------------------------------- actions

    def _choose(self) -> None:
        item = self.list.currentItem()
        if item is None or not item.data(KEY_ROLE) or not item.flags() & Qt.ItemFlag.ItemIsEnabled:
            return
        key = str(item.data(KEY_ROLE))
        self.hide()
        self.chosen.emit(key)

    def open_below(self, anchor: QWidget) -> None:
        """Show the popup next to ``anchor`` (below it, or above when there is no room), kept
        inside the screen it is on (the right panel's button is near the right screen edge)."""
        self.search.clear()
        self.populate()
        screen = anchor.screen()
        area = screen.availableGeometry()
        margin = 8
        width = min(max(anchor.width(), 440), area.width() - 2 * margin)
        top_left = anchor.mapToGlobal(QPoint(0, 0))
        below = area.bottom() - (top_left.y() + anchor.height()) - margin
        above = top_left.y() - area.top() - margin
        wanted = 460
        if below >= min(wanted, 300) or below >= above:
            height = max(min(wanted, below), 120)
            y = top_left.y() + anchor.height() + 4
        else:
            height = max(min(wanted, above), 120)
            y = top_left.y() - height - 4
        x = min(max(top_left.x(), area.left() + margin), area.right() - width - margin)
        self.setGeometry(x, y, width, height)
        self.show()
        self.search.setFocus()

    def eventFilter(self, obj: object, event: object) -> bool:  # noqa: N802 (Qt API)
        """Arrow keys and Enter in the search box drive the list."""
        if obj is self.search and isinstance(event, QKeyEvent):
            # ShortcutOverride, KeyPress and KeyRelease are all QKeyEvents: reacting to each
            # moved the selection several rows per key press.
            if event.type() != QEvent.Type.KeyPress:
                return False
            if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                self._step(1 if event.key() == Qt.Key.Key_Down else -1)
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._choose()
                return True
        return super().eventFilter(obj, event)  # type: ignore[arg-type]

    def _step(self, delta: int) -> None:
        row = self.list.currentRow()
        while 0 <= (row := row + delta) < self.list.count():
            item = self.list.item(row)
            if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                self.list.setCurrentRow(row)
                return
