"""The timeline strip: I/P frames of the clip being shown, plus draggable regions.

Layout maths and region editing are plain functions (testable without Qt); :class:`Timeline`
only paints and turns mouse input into those functions.  I-frames are drawn taller *and* in a
different colour, so the strip reads without relying on colour alone.

Mouse: drag on empty strip to create a region, drag a region's edge to resize it, click to seek,
right-click a region to delete it.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

Region = tuple[float, float]
EDGE_PX = 7
MIN_DRAG_PX = 5
FRAME_COLORS = {0: "#ffe600", 1: "#00c8e0", 2: "#ff6ec7", 3: "#9aa0a6"}  # I, P, B, S
FRAME_NAMES = {0: "I-frame", 1: "P-frame", 2: "B-frame", 3: "S-frame"}


# ------------------------------------------------------------------ pure helpers


def x_to_time(x: float, width: int, duration: float) -> float:
    """Pixel -> seconds (clamped to the clip)."""
    if width <= 0 or duration <= 0:
        return 0.0
    return float(min(max(x / width, 0.0), 1.0) * duration)


def time_to_x(t: float, width: int, duration: float) -> float:
    """Seconds -> pixel."""
    return 0.0 if duration <= 0 else t / duration * width


def bucket_types(types: NDArray[np.uint8], width: int) -> NDArray[np.int8]:
    """One frame type per pixel column (``-1`` = no frame).

    When several frames share a column the rarest, most important type wins: I over B/S over P,
    so a single I-frame in a 10 000-frame clip is still visible.
    """
    out = np.full(max(width, 0), -1, dtype=np.int8)
    n = len(types)
    if n == 0 or width <= 0:
        return out
    if n <= width:  # fewer frames than pixels: every pixel shows the frame that covers it
        return np.asarray(types[(np.arange(width) * n) // width], dtype=np.int8)
    cols = np.minimum((np.arange(n) * width) // n, width - 1)
    priority = {0: 3, 2: 2, 3: 2, 1: 1}
    best = np.zeros(width, dtype=np.int8)
    for frame_type, column in zip(types.tolist(), cols.tolist(), strict=True):
        rank = priority.get(frame_type, 1)
        if rank > best[column]:
            best[column] = rank
            out[column] = frame_type
    return out


def normalize_regions(
    regions: list[Region], duration: float, min_length: float = 0.04
) -> list[Region]:
    """Sort, clamp to ``[0, duration]``, drop tiny ones and merge overlaps."""
    cleaned = sorted(
        (max(0.0, min(a, b)), min(duration, max(a, b))) for a, b in regions if duration > 0
    )
    merged: list[Region] = []
    for start, end in cleaned:
        if end - start < min_length:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def add_region(regions: list[Region], start: float, end: float, duration: float) -> list[Region]:
    """Add ``start``..``end`` (either order) and merge with neighbours."""
    return normalize_regions([*regions, (start, end)], duration)


def region_at(regions: list[Region], t: float) -> int | None:
    """Index of the region containing time ``t``."""
    for i, (a, b) in enumerate(regions):
        if a <= t <= b:
            return i
    return None


def remove_region_at(regions: list[Region], t: float) -> list[Region]:
    """``regions`` without the one under ``t`` (unchanged if none)."""
    i = region_at(regions, t)
    return regions if i is None else [r for k, r in enumerate(regions) if k != i]


def edge_at(
    regions: list[Region], x: float, width: int, duration: float, tol: float = EDGE_PX
) -> tuple[int, int] | None:
    """``(region index, 0 for start edge / 1 for end edge)`` within ``tol`` pixels of ``x``."""
    for i, region in enumerate(regions):
        for side in (0, 1):
            if abs(time_to_x(region[side], width, duration) - x) <= tol:
                return i, side
    return None


def move_edge(
    regions: list[Region], index: int, side: int, t: float, duration: float
) -> list[Region]:
    """Drag one edge of one region to time ``t`` (edges may cross; the result is re-normalized)."""
    updated = list(regions)
    a, b = updated[index]
    updated[index] = (t, b) if side == 0 else (a, t)
    return normalize_regions(updated, duration, min_length=0.0)


# ------------------------------------------------------------------------ widget


class Timeline(QWidget):
    """See the module docstring."""

    regionsChanged = Signal(list)  # list[tuple[float, float]]
    seekRequested = Signal(float)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("timeline")
        self.setMinimumHeight(88)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setToolTip(
            "Frames of the video being shown (tall yellow = I-frame, cyan = P-frame).\n"
            "Drag to make a region, drag its edges to resize, right-click to delete, click to seek."
        )
        self.types: NDArray[np.uint8] = np.zeros(0, dtype=np.uint8)
        self.duration = 0.0
        self.position = 0.0
        self.regions: list[Region] = []
        self._drag_start: float | None = None
        self._drag_now: float | None = None
        self._drag_press_x = 0.0
        self._edge: tuple[int, int] | None = None

    # -------------------------------------------------------------------- model

    def set_frames(self, types: NDArray[np.uint8], duration: float) -> None:
        """Show these frame types spanning ``duration`` seconds."""
        self.types = np.asarray(types, dtype=np.uint8)
        self.duration = duration
        self.regions = normalize_regions(self.regions, duration)
        self.update()

    def set_position(self, seconds: float) -> None:
        self.position = seconds
        self.update()

    def set_regions(self, regions: list[Region]) -> None:
        """Replace the regions without emitting ``regionsChanged``."""
        self.regions = normalize_regions([(a, b) for a, b in regions], self.duration or 1e9, 0.0)
        self.update()

    def summary(self) -> str:
        """Text for accessibility / status: counts of each frame type."""
        if not len(self.types):
            return "no frames"
        counts = {FRAME_NAMES[t]: int((self.types == t).sum()) for t in np.unique(self.types)}
        return ", ".join(f"{n} {name}s" for name, n in counts.items())

    # -------------------------------------------------------------------- mouse

    def _t(self, x: float) -> float:
        return x_to_time(x, self.width(), self.duration)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt API)
        x = event.position().x()
        if event.button() == Qt.MouseButton.RightButton:
            updated = remove_region_at(self.regions, self._t(x))
            if updated != self.regions:
                self.regions = updated
                self.regionsChanged.emit(list(updated))
                self.update()
            return
        if event.button() != Qt.MouseButton.LeftButton or self.duration <= 0:
            return
        self._drag_press_x = x
        self._edge = edge_at(self.regions, x, self.width(), self.duration)
        self._drag_start = None if self._edge else self._t(x)
        self._drag_now = self._drag_start

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt API)
        x = event.position().x()
        if not event.buttons() & Qt.MouseButton.LeftButton:
            hover = edge_at(self.regions, x, self.width(), self.duration)
            self.setCursor(Qt.CursorShape.SizeHorCursor if hover else Qt.CursorShape.ArrowCursor)
            return
        if self._edge is not None:
            index, side = self._edge
            self.regions = move_edge(self.regions, index, side, self._t(x), self.duration)
            # the edge may have been merged away; find it again by position
            self._edge = edge_at(self.regions, x, self.width(), self.duration) or self._edge
        elif self._drag_start is not None:
            self._drag_now = self._t(x)
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt API)
        if event.button() != Qt.MouseButton.LeftButton or self.duration <= 0:
            return
        x = event.position().x()
        moved = abs(x - self._drag_press_x) >= MIN_DRAG_PX
        if self._edge is not None:
            if moved:
                self.regions = normalize_regions(self.regions, self.duration)
                self.regionsChanged.emit(list(self.regions))
        elif self._drag_start is not None:
            if moved:
                self.regions = add_region(self.regions, self._drag_start, self._t(x), self.duration)
                self.regionsChanged.emit(list(self.regions))
            else:
                self.seekRequested.emit(self._t(x))
        self._drag_start = self._drag_now = None
        self._edge = None
        self.update()

    # -------------------------------------------------------------------- paint

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 (Qt API)
        painter = QPainter(self)
        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), QColor("#0b0b10"))
        top, strip_h = 22, h - 22 - 6
        columns = bucket_types(self.types, w)
        for x, frame_type in enumerate(columns.tolist()):
            if frame_type < 0:
                continue
            tall = frame_type == 0  # I-frames reach the top; the rest sit lower
            y0 = top if tall else top + int(strip_h * 0.35)
            painter.fillRect(
                QRectF(x, y0, 1.0, top + strip_h - y0), QColor(FRAME_COLORS[frame_type])
            )
        for start, end in self.regions:
            self._draw_region(painter, start, end, top, strip_h, solid=True)
        if self._drag_start is not None and self._drag_now is not None:
            self._draw_region(painter, self._drag_start, self._drag_now, top, strip_h, solid=False)
        head = time_to_x(self.position, w, self.duration)
        painter.setPen(QPen(QColor("#ffffff"), 2))
        painter.drawLine(QPointF(head, 0), QPointF(head, h))
        painter.setPen(QColor("#c9d1d9"))
        legend = "I-frame (tall, yellow)   P-frame (cyan)" if len(self.types) else "No clip loaded"
        painter.drawText(8, 15, legend)
        if self.hasFocus():
            painter.setPen(QPen(QColor("#00f0ff"), 3))
            painter.drawRect(self.rect().adjusted(1, 1, -2, -2))
        painter.end()

    def _draw_region(
        self, painter: QPainter, a: float, b: float, top: int, strip_h: int, *, solid: bool
    ) -> None:
        w = self.width()
        x0, x1 = sorted((time_to_x(a, w, self.duration), time_to_x(b, w, self.duration)))
        color = QColor("#ff2d95")
        color.setAlpha(110 if solid else 60)
        painter.fillRect(QRectF(x0, top, x1 - x0, strip_h), color)
        painter.setPen(QPen(QColor("#ff2d95"), 3))
        painter.drawLine(QPointF(x0, top), QPointF(x0, top + strip_h))
        painter.drawLine(QPointF(x1, top), QPointF(x1, top + strip_h))
