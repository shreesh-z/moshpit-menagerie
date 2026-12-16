"""The media bin: drop clips in, see thumbnails, metadata and whether they are prepared.

Each tile shows a 16:9 thumbnail, the file name (elided in the middle), a metadata line
(``5.2 s · 480x270 · 25 fps``) and two chips, ``Proxy`` and ``Full``: a check icon once the
glitch-ready MPEG-4 version of the clip is in the cache (see ``core/normalize.py``), a dash
while it will still be built the first time it is needed.  The clip loaded in the player is
marked SOURCE and the partner clip PARTNER (text, not just colour).  Thumbnails, metadata and
badges are computed in a background job.

Keys and menu: Enter loads, Delete removes from the bin (the file on disk is never touched),
right-click offers Load, Use as partner, Reveal in file manager and Remove.  An empty bin draws
a dashed drop zone.  Items can be dragged out as file URLs (e.g. onto a "source" or "clip_b"
field).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QMimeData,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from moshpit_menagerie.core import normalize, preview
from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.gui.icons import pixmap
from moshpit_menagerie.gui.jobs import Job, JobContext, JobManager, JobState
from moshpit_menagerie.gui.theme import Palette, active_palette

PATH_ROLE = Qt.ItemDataRole.UserRole
THUMB_ROLE = Qt.ItemDataRole.UserRole + 1  # QPixmap
META_ROLE = Qt.ItemDataRole.UserRole + 2  # "5.2 s · 480x270 · 25 fps"
PROXY_ROLE = Qt.ItemDataRole.UserRole + 3  # bool | None (None = still checking)
FULL_ROLE = Qt.ItemDataRole.UserRole + 4
STATE_ROLE = Qt.ItemDataRole.UserRole + 5  # "" | "unreadable"
TEXT_BLOCK = 66  # px under the thumbnail: name, metadata, chips
MAX_THUMB_H = 150
SCROLLBAR_ROOM = 16  # px kept free for the (14 px) vertical scrollbar


def badge_text(path: Path, proxy: bool | None, full: bool | None) -> str:
    """Plain-text form of a tile (item text, search and accessibility): name plus the badges."""

    def mark(value: bool | None) -> str:
        return "…" if value is None else ("✓" if value else "✗")

    return f"{path.name}\nproxy {mark(proxy)}   full {mark(full)}"


def meta_text(duration: float, width: int, height: int, fps: float) -> str:
    """``5.16 s · 480x270 · 25 fps`` (fps without a trailing ``.0``)."""
    return f"{duration:.1f} s · {width}x{height} · {fps:g} fps"


class TileDelegate(QStyledItemDelegate):
    """Paints a bin tile from the item's data roles and the active palette."""

    def __init__(self, bin_: MediaBin) -> None:
        super().__init__(bin_)
        self.bin = bin_

    def _thumb_height(self, width: int) -> int:
        return min(int((width - 16) * 9 / 16), MAX_THUMB_H)

    def sizeHint(  # noqa: N802 (Qt API)
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        width = self.bin.tile_width()
        return QSize(width, self._thumb_height(width) + TEXT_BLOCK + 16)

    def paint(  # noqa: N802 (Qt API)
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        pal = active_palette()
        path: Path = index.data(PATH_ROLE)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        role = self.bin.role_of(path)
        rect = QRectF(option.rect).adjusted(2, 2, -2, -2)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(pal.hover if hovered and not selected else pal.surface))
        border = pal.accent if selected or role else pal.border
        painter.setPen(QPen(QColor(border), 2 if selected or role else 1))
        painter.drawRoundedRect(rect, pal.radius_lg, pal.radius_lg)

        thumb_h = self._thumb_height(int(rect.width()))
        thumb = QRectF(rect.left() + 8, rect.top() + 8, rect.width() - 16, thumb_h)
        self._paint_thumb(painter, pal, thumb, index.data(THUMB_ROLE), role)

        y = thumb.bottom() + 6
        font = QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(pal.text))
        name = painter.fontMetrics().elidedText(
            path.name, Qt.TextElideMode.ElideMiddle, int(rect.width()) - 16
        )
        painter.drawText(
            QRectF(thumb.left(), y, thumb.width(), 20), Qt.AlignmentFlag.AlignVCenter, name
        )
        small = QFont(option.font)
        small.setPointSizeF(small.pointSizeF() - 1.5)
        painter.setFont(small)
        painter.setPen(QColor(pal.text_muted))
        state = index.data(STATE_ROLE)
        meta = (
            "unreadable: not a video?"
            if state == "unreadable"
            else (index.data(META_ROLE) or "reading...")
        )
        painter.drawText(
            QRectF(thumb.left(), y + 20, thumb.width(), 18),
            Qt.AlignmentFlag.AlignVCenter,
            str(meta),
        )
        chip_x = thumb.left()
        for label, value in (("Proxy", index.data(PROXY_ROLE)), ("Full", index.data(FULL_ROLE))):
            chip_x += self._paint_chip(painter, pal, chip_x, y + 40, label, value) + 6
        painter.restore()

    @staticmethod
    def _paint_thumb(
        painter: QPainter, pal: Palette, rect: QRectF, thumb: QPixmap | None, role: str
    ) -> None:
        clip = QPainterPath()
        clip.addRoundedRect(rect, 8, 8)
        painter.save()
        painter.setClipPath(clip)
        painter.fillRect(rect, QColor(pal.deep))
        if isinstance(thumb, QPixmap) and not thumb.isNull():
            scaled = thumb.scaled(
                rect.size().toSize(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,  # 16:9 crop, centred
                Qt.TransformationMode.SmoothTransformation,
            )
            dx = (scaled.width() - rect.width()) / 2
            dy = (scaled.height() - rect.height()) / 2
            painter.drawPixmap(QPointF(rect.left() - dx, rect.top() - dy), scaled)
        painter.restore()
        if role:
            font = QFont(painter.font())
            font.setBold(True)
            font.setPointSizeF(max(font.pointSizeF() - 1, 7))
            painter.setFont(font)
            w = painter.fontMetrics().horizontalAdvance(role) + 14
            tag = QRectF(rect.left() + 6, rect.top() + 6, w, 20)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal.accent))
            painter.drawRoundedRect(tag, 10, 10)
            painter.setPen(QColor(pal.accent_text))
            painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, role)

    @staticmethod
    def _paint_chip(
        painter: QPainter, pal: Palette, x: float, y: float, label: str, value: bool | None
    ) -> float:
        """A ``✓ Proxy`` chip: icon + text; a dash icon while it is not prepared yet."""
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(label) + 14 + 18
        chip = QRectF(x, y, width, 20)
        ready = value is True
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(pal.ok if ready else pal.border_strong), 1))
        painter.drawRoundedRect(chip, 10, 10)
        icon = pixmap(
            "check" if ready else "x" if value is False else "ellipsis",
            pal.ok if ready else pal.text_muted,
        )
        painter.drawPixmap(
            QPointF(x + 6, y + 4),
            icon.scaled(
                12,
                12,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ),
        )
        painter.setPen(QColor(pal.text if ready else pal.text_muted))
        painter.drawText(QRectF(x + 21, y, width - 21, 20), Qt.AlignmentFlag.AlignVCenter, label)
        return width


class MediaBin(QListWidget):
    """See the module docstring."""

    fileActivated = Signal(object)  # Path: double-click / Enter
    filesAdded = Signal(list)  # list[Path]
    filesRemoved = Signal(list)  # list[Path]
    partnerRequested = Signal(object)  # Path: "Use as partner"
    message = Signal(str)

    def __init__(self, jobs: JobManager, ffglitch_dir: Callable[[], str | None]) -> None:
        super().__init__()
        self.jobs = jobs
        self.ffglitch_dir = ffglitch_dir
        self.source: Path | None = None
        self.partner: Path | None = None
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setUniformItemSizes(False)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setSpacing(6)
        self.setItemDelegate(TileDelegate(self))
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        # The drop target is the viewport, and Qt leaves it rejecting drops after the view-mode
        # setters above (Movement.Static turns it off); without this no outside drag is accepted.
        self.viewport().setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self.setAccessibleName("Media bin")
        self.setToolTip(
            "Drop video files here. Double-click (or Enter) to load a clip, Delete to remove it\n"
            "from the bin. Proxy / Full ✓ = prepared and cached, otherwise built when first needed."
        )
        self.itemActivated.connect(lambda item: self.fileActivated.emit(item.data(PATH_ROLE)))
        self._items: dict[Path, QListWidgetItem] = {}

    def tile_width(self) -> int:
        """Tile width: the bin's width minus a fixed scrollbar allowance.

        It must not depend on whether the vertical scrollbar is currently shown: tiles taller
        than the bin make it appear, which narrows the viewport, which changes the tile
        height... an endless relayout loop.
        """
        return max(self.width() - 2 * self.frameWidth() - 2 * self.spacing() - SCROLLBAR_ROOM, 120)

    def resizeEvent(self, event: object) -> None:  # noqa: N802 (Qt API)
        """Tiles follow the panel width (one column, no sideways scrolling)."""
        super().resizeEvent(event)  # type: ignore[arg-type]
        self.doItemsLayout()

    # --------------------------------------------------------------------- content

    def paths(self) -> list[Path]:
        return list(self._items)

    def selected_path(self) -> Path | None:
        item = self.currentItem()
        return item.data(PATH_ROLE) if item else None

    def role_of(self, path: Path) -> str:
        """``"SOURCE"``, ``"PARTNER"`` (or both) for the clips the player and recipe use."""
        parts = []
        if path == self.source:
            parts.append("SOURCE")
        if path == self.partner:
            parts.append("PARTNER")
        return " + ".join(parts)

    def set_markers(self, source: Path | None, partner: Path | None) -> None:
        """Mark the loaded clip and the partner clip on their tiles."""
        self.source, self.partner = source, partner
        self.viewport().update()

    def add_file(self, path: Path) -> bool:
        """Add ``path`` (ignored if already present or not a file); returns whether it was added."""
        path = path.expanduser().resolve()
        if path in self._items:
            return False
        if not path.is_file():
            self.message.emit(f"{path} is not a file.")
            return False
        item = QListWidgetItem(badge_text(path, None, None))
        item.setData(PATH_ROLE, path)
        item.setData(PROXY_ROLE, None)
        item.setData(FULL_ROLE, None)
        item.setToolTip(str(path))
        self._items[path] = item
        self.addItem(item)
        self.refresh(path)
        self.filesAdded.emit([path])
        return True

    def remove_file(self, path: Path) -> bool:
        """Take ``path`` out of the bin (the file itself is left alone)."""
        item = self._items.pop(path, None)
        if item is None:
            return False
        self.takeItem(self.row(item))
        self.filesRemoved.emit([path])
        return True

    def remove_selected(self) -> None:
        path = self.selected_path()
        if path is not None:
            self.remove_file(path)

    def refresh(self, path: Path) -> None:
        """(Re)compute the thumbnail, metadata and badges of ``path`` in a background job."""
        ffglitch = self.ffglitch_dir()

        def work(ctx: JobContext) -> dict[str, Any]:
            info = probe(path)
            return {
                "thumb": preview.thumbnail(path),
                "meta": meta_text(info.duration, info.width, info.height, float(info.fps)),
                "proxy": normalize.is_cached(path, proxy=True, ffglitch_dir=ffglitch),
                "full": normalize.is_cached(path, proxy=False, ffglitch_dir=ffglitch),
            }

        self.jobs.submit(
            f"Inspect {path.name}", work, kind="inspect", on_done=lambda j: self._done(path, j)
        )

    def _done(self, path: Path, job: Job) -> None:
        item = self._items.get(path)
        if item is None:
            return
        if job.state is JobState.FAILED:
            item.setData(STATE_ROLE, "unreadable")
            item.setText(f"{path.name}\n(unreadable)")
            item.setToolTip(f"{path}\n{job.error}")
            self.message.emit(
                f"Could not read {path.name}: {job.error.splitlines()[0] if job.error else ''}"
            )
            return
        if job.state is not JobState.DONE:
            return
        info = job.result
        item.setData(STATE_ROLE, "")
        item.setData(PROXY_ROLE, bool(info["proxy"]))
        item.setData(FULL_ROLE, bool(info["full"]))
        item.setData(META_ROLE, info["meta"])
        item.setData(THUMB_ROLE, QPixmap(str(info["thumb"])))
        item.setText(badge_text(path, info["proxy"], info["full"]))
        self.viewport().update()

    # ------------------------------------------------------------- keys and menu

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt API)
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.currentItem():
            self.remove_selected()
            return
        super().keyPressEvent(event)

    def _context_menu(self, pos: QPoint) -> None:
        item = self.itemAt(pos)
        if item is None:
            return
        self.setCurrentItem(item)
        path: Path = item.data(PATH_ROLE)
        menu = QMenu(self)
        menu.addAction("Load  (Enter)", lambda: self.fileActivated.emit(path))
        menu.addAction("Use as partner", lambda: self.partnerRequested.emit(path))
        menu.addAction("Reveal in file manager", lambda: self.reveal(path))
        menu.addSeparator()
        menu.addAction("Remove from bin  (Delete)", lambda: self.remove_file(path))
        menu.exec(self.viewport().mapToGlobal(pos))

    @staticmethod
    def reveal(path: Path) -> None:
        """Open the clip's folder in the desktop's file manager."""
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    # --------------------------------------------------------------------- paint

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 (Qt API)
        super().paintEvent(event)
        if self.count():
            return
        pal = active_palette()
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        zone = QRectF(self.viewport().rect()).adjusted(12, 12, -12, -12)
        pen = QPen(QColor(pal.border_strong), 2, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(zone, pal.radius_lg, pal.radius_lg)
        icon = pixmap("upload", pal.text_muted)
        painter.drawPixmap(
            QPointF(zone.center().x() - 20, zone.center().y() - 44),
            icon.scaled(
                40,
                40,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            ),
        )
        painter.setPen(QColor(pal.text_muted))
        painter.drawText(
            zone.adjusted(0, 30, 0, 0), Qt.AlignmentFlag.AlignCenter, "Drop videos here"
        )
        painter.end()

    # ------------------------------------------------------------------ drag & drop

    def mimeData(self, items: Sequence[QListWidgetItem]) -> QMimeData:  # noqa: N802 (Qt API)
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(i.data(PATH_ROLE))) for i in items])
        return data

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 (Qt API)
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:  # noqa: N802 (Qt API)
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 (Qt API)
        added = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        for name in added:
            self.add_file(Path(name))
        event.acceptProposedAction() if added else event.ignore()
