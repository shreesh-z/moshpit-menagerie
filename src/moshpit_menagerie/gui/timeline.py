"""The timeline strip: I/P frames of the clip being shown, plus draggable regions.

Layout maths and region editing are plain functions (testable without Qt); :class:`Timeline`
only paints and turns mouse input into those functions.  I-frames are drawn taller *and* in a
different colour, so the strip reads without relying on colour alone.

Mouse: drag on empty strip to create a region, drag a region's edge to resize it, click to seek,
right-click a region to delete it.  Hovering shows the time, frame number and frame type under
the cursor.  Keyboard (when the strip has focus): Home / End jump to the start / end.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QMouseEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from moshpit_menagerie.gui.theme import Palette, active_palette

Region = tuple[float, float]
EDGE_PX = 7
MIN_DRAG_PX = 5
FRAME_NAMES = {0: "I-frame", 1: "P-frame", 2: "B-frame", 3: "S-frame"}
RULER_H = 22
LEGEND_H = 26
STEPS = (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600)


def frame_color(palette: Palette, frame_type: int) -> QColor:
    """Colour of an I/P/B/S frame in the active theme."""
    hexes = {0: palette.frame_i, 1: palette.frame_p, 2: palette.frame_b, 3: palette.frame_s}
    return QColor(hexes.get(frame_type, palette.frame_s))


# ------------------------------------------------------------------ pure helpers


def nice_step(duration: float, width: int, min_px: int = 80) -> float:
    """The smallest "round" tick spacing (seconds) that keeps labels at least ``min_px`` apart."""
    if duration <= 0 or width <= 0:
        return STEPS[-1]
    for step in STEPS:
        if step / duration * width >= min_px:
            return float(step)
    return float(STEPS[-1])


def ruler_ticks(duration: float, width: int) -> list[tuple[float, bool]]:
    """``(time, labelled)`` for every ruler tick: a label at each step, 4 minor ticks between."""
    step = nice_step(duration, width)
    ticks: list[tuple[float, bool]] = []
    if duration <= 0:
        return ticks
    minor = step / 5
    n = int(duration / minor + 1e-9)
    for i in range(n + 1):
        ticks.append((i * minor, i % 5 == 0))
    return ticks


def tick_label(t: float, step: float) -> str:
    """``12`` -> ``12s``, ``72`` -> ``1:12``; fractions only when the step is below a second."""
    if t >= 60 or step >= 60:
        minutes, seconds = divmod(int(round(t)), 60)
        return f"{minutes}:{seconds:02d}"
    return f"{t:.1f}s" if step < 1 else f"{int(round(t))}s"


def format_time(t: float) -> str:
    """``83.4`` -> ``01:23.40``."""
    minutes, rest = divmod(max(t, 0.0), 60)
    return f"{int(minutes):02d}:{rest:05.2f}"


def frame_at(types: NDArray[np.uint8], t: float, duration: float) -> tuple[int, int] | None:
    """``(frame index, frame type)`` at time ``t``, or None for an empty strip."""
    if not len(types) or duration <= 0:
        return None
    index = min(max(int(t / duration * len(types)), 0), len(types) - 1)
    return index, int(types[index])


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
        self.setMinimumHeight(RULER_H + 46 + LEGEND_H)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setToolTip(
            "Frames of the video being shown (tall = I-frame, short = P-frame).\n"
            "Drag to make a region, drag its edges to resize,\n"
            "right-click to delete, click to seek.\n"
            "Home / End jump to the start / end."
        )
        self.types: NDArray[np.uint8] = np.zeros(0, dtype=np.uint8)
        self.duration = 0.0
        self.position = 0.0
        self.regions: list[Region] = []
        self._drag_start: float | None = None
        self._drag_now: float | None = None
        self._drag_press_x = 0.0
        self._edge: tuple[int, int] | None = None
        self._hover_x: float | None = None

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

    def readout_at(self, x: float) -> str:
        """What the hover label says at pixel ``x``: time, frame number and frame type."""
        t = self._t(x)
        found = frame_at(self.types, t, self.duration)
        if found is None:
            return format_time(t)
        index, frame_type = found
        return f"{format_time(t)}  ·  frame {index}  ·  {FRAME_NAMES.get(frame_type, '?')}"

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt API)
        if self.duration > 0 and event.key() == Qt.Key.Key_Home:
            self.seekRequested.emit(0.0)
        elif self.duration > 0 and event.key() == Qt.Key.Key_End:
            self.seekRequested.emit(self.duration)
        else:
            super().keyPressEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt API)
        self._hover_x = None
        self.update()
        super().leaveEvent(event)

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
        self._hover_x = x
        if not event.buttons() & Qt.MouseButton.LeftButton:
            hover = edge_at(self.regions, x, self.width(), self.duration)
            self.setCursor(Qt.CursorShape.SizeHorCursor if hover else Qt.CursorShape.ArrowCursor)
            self.update()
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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = active_palette()
        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), QColor(pal.deep))
        if not len(self.types):
            self._paint_empty(painter, pal)
            painter.end()
            return
        top, strip_h = RULER_H + 4, h - RULER_H - LEGEND_H - 6
        self._paint_ruler(painter, pal)
        columns = bucket_types(self.types, w)
        for x, frame_type in enumerate(columns.tolist()):
            if frame_type < 0:
                continue
            tall = frame_type == 0  # I-frames reach the top; the rest sit lower
            y0 = top if tall else top + int(strip_h * 0.35)
            painter.fillRect(QRectF(x, y0, 1.0, top + strip_h - y0), frame_color(pal, frame_type))
        for start, end in self.regions:
            self._draw_region(painter, pal, start, end, top, strip_h, solid=True)
        if self._drag_start is not None and self._drag_now is not None:
            self._draw_region(
                painter, pal, self._drag_start, self._drag_now, top, strip_h, solid=False
            )
        self._paint_hover(painter, pal, top, strip_h)
        self._paint_playhead(painter, pal, h - LEGEND_H)
        self._paint_legend(painter, pal, h - LEGEND_H)
        if self.hasFocus():
            painter.setPen(QPen(QColor(pal.focus), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(self.rect().adjusted(1, 1, -2, -2))
        painter.end()

    def _paint_empty(self, painter: QPainter, pal: Palette) -> None:
        painter.setPen(QColor(pal.text_muted))
        painter.drawText(
            self.rect(),
            Qt.AlignmentFlag.AlignCenter,
            "No clip loaded\nThe I-frames and P-frames of the clip appear here",
        )

    def _paint_ruler(self, painter: QPainter, pal: Palette) -> None:
        w = self.width()
        step = nice_step(self.duration, w)
        small = QFont(painter.font())
        small.setPointSizeF(max(small.pointSizeF() - 2, 7))
        painter.setFont(small)
        painter.setPen(QPen(QColor(pal.border_strong), 1))
        painter.drawLine(0, RULER_H, w, RULER_H)
        for t, labelled in ruler_ticks(self.duration, w):
            x = int(time_to_x(t, w, self.duration))
            painter.setPen(QPen(QColor(pal.border_strong if not labelled else pal.text_muted), 1))
            painter.drawLine(x, RULER_H - (9 if labelled else 4), x, RULER_H)
            if labelled and x < w - 30:
                painter.setPen(QColor(pal.text_muted))
                painter.drawText(x + 3, 11, tick_label(t, step))

    def _paint_playhead(self, painter: QPainter, pal: Palette, bottom: int) -> None:
        x = time_to_x(self.position, self.width(), self.duration)
        painter.setPen(QPen(QColor(pal.playhead), 2))
        painter.drawLine(QPointF(x, 6), QPointF(x, bottom))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(pal.playhead))  # a small handle on top
        painter.drawRoundedRect(QRectF(x - 5, 0, 10, 10), 3, 3)

    def _paint_hover(self, painter: QPainter, pal: Palette, top: int, strip_h: int) -> None:
        if self._hover_x is None or self._drag_start is not None or self._edge is not None:
            return
        x = min(max(self._hover_x, 0.0), self.width() - 1.0)
        painter.setPen(QPen(QColor(pal.text_muted), 1, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(x, top), QPointF(x, top + strip_h))
        text = self.readout_at(x)
        metrics = painter.fontMetrics()
        box_w, box_h = metrics.horizontalAdvance(text) + 16, metrics.height() + 8
        left = min(max(x + 10, 4.0), self.width() - box_w - 4.0)
        box = QRectF(left, top + 4, box_w, box_h)
        painter.setPen(QPen(QColor(pal.border_strong), 1))
        painter.setBrush(QColor(pal.surface))
        painter.drawRoundedRect(box, 6, 6)
        painter.setPen(QColor(pal.text))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_legend(self, painter: QPainter, pal: Palette, y: int) -> None:
        """Swatch chips: shape (tall / short bar), colour and name, so colour is never alone."""
        small = QFont(painter.font())
        small.setPointSizeF(max(small.pointSizeF() - 1.5, 7))
        painter.setFont(small)
        metrics = painter.fontMetrics()
        x = 8
        present = [t for t in (0, 1, 2, 3) if (self.types == t).any()]
        for frame_type in present:
            tall = frame_type == 0
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(frame_color(pal, frame_type))
            painter.drawRoundedRect(QRectF(x, y + (5 if tall else 11), 6, 16 if tall else 10), 2, 2)
            label = FRAME_NAMES[frame_type]
            painter.setPen(QColor(pal.text_muted))
            painter.drawText(x + 12, y + 4, metrics.horizontalAdvance(label) + 2, 22,
                             Qt.AlignmentFlag.AlignVCenter, label)  # fmt: skip
            x += 12 + metrics.horizontalAdvance(label) + 16
        region = QColor(pal.region)
        region.setAlpha(150)
        painter.setPen(QPen(QColor(pal.region), 1))
        painter.setBrush(region)
        painter.drawRoundedRect(QRectF(x, y + 8, 14, 12), 2, 2)
        painter.setPen(QColor(pal.text_muted))
        hint = "Region (drag on the strip)"
        painter.drawText(x + 20, y + 4, metrics.horizontalAdvance(hint) + 2, 22,
                         Qt.AlignmentFlag.AlignVCenter, hint)  # fmt: skip

    def _draw_region(
        self,
        painter: QPainter,
        pal: Palette,
        a: float,
        b: float,
        top: int,
        strip_h: int,
        *,
        solid: bool,
    ) -> None:
        w = self.width()
        x0, x1 = sorted((time_to_x(a, w, self.duration), time_to_x(b, w, self.duration)))
        color = QColor(pal.region)
        color.setAlpha(110 if solid else 60)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRect(QRectF(x0, top, x1 - x0, strip_h))
        painter.setPen(QPen(QColor(pal.region), 2))
        painter.drawLine(QPointF(x0, top), QPointF(x0, top + strip_h))
        painter.drawLine(QPointF(x1, top), QPointF(x1, top + strip_h))
        if solid:  # grab bars: the edges can be dragged
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal.region))
            mid = top + strip_h / 2
            for x in (x0, x1):
                painter.drawRoundedRect(QRectF(x - 4, mid - 13, 8, 26), 3, 3)
            painter.setPen(QPen(QColor(pal.accent_text), 1))
            for x in (x0, x1):
                painter.drawLine(QPointF(x, mid - 6), QPointF(x, mid + 6))

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt API)
        """Repaint with the new palette when the stylesheet (theme) changes."""
        if event.type() == QEvent.Type.StyleChange:
            self.update()
        super().changeEvent(event)
