"""The media bin: drop clips in, see thumbnails and whether they are already prepared.

Each item shows two badges: ``proxy`` and ``full`` are ``✓`` once the glitch-ready MPEG-4
version of the clip is in the cache (see ``core/normalize.py``), ``✗`` while it will still be
built the first time it is needed.  Thumbnails and badges are computed in background jobs.
Items can be dragged out as file URLs (e.g. onto a "source" or "clip_b" field).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtCore import QMimeData, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QIcon, QPixmap, QResizeEvent
from PySide6.QtWidgets import QAbstractItemView, QListView, QListWidget, QListWidgetItem

from moshpit_menagerie.core import normalize, preview
from moshpit_menagerie.gui.jobs import Job, JobContext, JobManager, JobState

PATH_ROLE = Qt.ItemDataRole.UserRole
ICON_SIZE = QSize(160, 90)


def badge_text(path: Path, proxy: bool | None, full: bool | None) -> str:
    """Item label: the file name plus the two cache badges (``…`` while still being checked)."""

    def mark(value: bool | None) -> str:
        return "…" if value is None else ("✓" if value else "✗")

    return f"{path.name}\nproxy {mark(proxy)}   full {mark(full)}"


class MediaBin(QListWidget):
    """See the module docstring."""

    fileActivated = Signal(object)  # Path: double-click / Enter
    filesAdded = Signal(list)  # list[Path]
    message = Signal(str)

    def __init__(self, jobs: JobManager, ffglitch_dir: Callable[[], str | None]) -> None:
        super().__init__()
        self.jobs = jobs
        self.ffglitch_dir = ffglitch_dir
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setIconSize(ICON_SIZE)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setSpacing(8)
        self.setGridSize(QSize(200, 176))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        # The drop target is the viewport, and Qt leaves it rejecting drops after the view-mode
        # setters above (Movement.Static turns it off); without this no outside drag is accepted.
        self.viewport().setAcceptDrops(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setToolTip(
            "Drop video files here. Double-click (or Enter) to load a clip.\n"
            "proxy/full ✓ = prepared and cached, ✗ = built the first time it is needed."
        )
        self.itemActivated.connect(lambda item: self.fileActivated.emit(item.data(PATH_ROLE)))
        self._items: dict[Path, QListWidgetItem] = {}

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802 (Qt API)
        """One column of tiles that always fits the panel (no sideways scrolling)."""
        super().resizeEvent(event)
        width = max(120, self.viewport().width() - 2 * self.spacing() - 4)
        if width != self.gridSize().width():
            self.setGridSize(QSize(width, 176))

    # --------------------------------------------------------------------- content

    def paths(self) -> list[Path]:
        return list(self._items)

    def selected_path(self) -> Path | None:
        item = self.currentItem()
        return item.data(PATH_ROLE) if item else None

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
        item.setToolTip(str(path))
        item.setSizeHint(QSize(190, 168))
        self._items[path] = item
        self.addItem(item)
        self.refresh(path)
        self.filesAdded.emit([path])
        return True

    def refresh(self, path: Path) -> None:
        """(Re)compute the thumbnail and badges of ``path`` in a background job."""
        ffglitch = self.ffglitch_dir()

        def work(ctx: JobContext) -> dict[str, Any]:
            return {
                "thumb": preview.thumbnail(path),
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
            item.setText(f"{path.name}\n(unreadable)")
            item.setToolTip(f"{path}\n{job.error}")
            self.message.emit(
                f"Could not read {path.name}: {job.error.splitlines()[0] if job.error else ''}"
            )
            return
        if job.state is not JobState.DONE:
            return
        info = job.result
        item.setText(badge_text(path, info["proxy"], info["full"]))
        item.setIcon(QIcon(QPixmap(str(info["thumb"]))))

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
