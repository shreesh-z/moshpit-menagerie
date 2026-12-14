from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402

from moshpit_menagerie.gui import timeline as tl  # noqa: E402


def test_time_pixel_mapping_roundtrips_and_clamps() -> None:
    assert tl.x_to_time(250, 500, 10.0) == 5.0
    assert tl.time_to_x(5.0, 500, 10.0) == 250
    assert tl.x_to_time(-30, 500, 10.0) == 0.0 and tl.x_to_time(900, 500, 10.0) == 10.0
    assert tl.x_to_time(5, 0, 10.0) == 0.0 and tl.time_to_x(1, 100, 0.0) == 0.0


def test_bucketing_keeps_rare_i_frames_visible() -> None:
    types = np.ones(10_000, dtype=np.uint8)
    types[4321] = 0
    cols = tl.bucket_types(types, 100)
    assert (cols == 0).sum() == 1 and (cols == 1).sum() == 99
    assert cols[43] == 0  # frame 4321 of 10000 lands in column 43
    assert (tl.bucket_types(np.zeros(0, np.uint8), 50) == -1).all()
    short = tl.bucket_types(np.array([0, 1, 1], np.uint8), 300)  # more pixels than frames
    assert (short >= 0).all() and short[0] == 0 and short[-1] == 1


def test_region_editing_rules() -> None:
    assert tl.add_region([], 5.0, 2.0, 10.0) == [(2.0, 5.0)]  # either order
    assert tl.add_region([(2.0, 5.0)], 4.0, 8.0, 10.0) == [(2.0, 8.0)]  # merged
    assert tl.add_region([(2.0, 3.0)], 6.0, 7.0, 10.0) == [(2.0, 3.0), (6.0, 7.0)]
    assert tl.add_region([], -3.0, 50.0, 10.0) == [(0.0, 10.0)]  # clamped to the clip
    assert tl.add_region([], 1.0, 1.01, 10.0) == []  # too small to be a region
    regions = [(1.0, 2.0), (4.0, 6.0)]
    assert tl.remove_region_at(regions, 5.0) == [(1.0, 2.0)]
    assert tl.remove_region_at(regions, 3.0) == regions
    assert tl.region_at(regions, 1.5) == 0 and tl.region_at(regions, 3.0) is None


def test_edge_hit_testing_and_dragging() -> None:
    regions = [(2.0, 4.0)]  # at width 100 / duration 10: x = 20 and 40
    assert tl.edge_at(regions, 22, 100, 10.0) == (0, 0)
    assert tl.edge_at(regions, 38, 100, 10.0) == (0, 1)
    assert tl.edge_at(regions, 30, 100, 10.0) is None
    assert tl.move_edge(regions, 0, 1, 7.0, 10.0) == [(2.0, 7.0)]
    assert tl.move_edge(regions, 0, 0, 9.0, 10.0) == [(4.0, 9.0)] or tl.move_edge(
        regions, 0, 0, 9.0, 10.0
    ) == [(4.0, 9.0)]  # dragging the start past the end flips them


def mouse(
    kind: QEvent.Type, x: float, button: Qt.MouseButton, buttons: Qt.MouseButton
) -> QMouseEvent:
    return QMouseEvent(
        kind, QPointF(x, 20), QPointF(x, 20), button, buttons, Qt.KeyboardModifier.NoModifier
    )


@pytest.fixture
def timeline(qtbot) -> tl.Timeline:  # type: ignore[no-untyped-def]
    widget = tl.Timeline()
    qtbot.addWidget(widget)
    widget.resize(500, 90)
    widget.set_frames(np.array([0] + [1] * 99, dtype=np.uint8), 10.0)  # 10 s, I then P
    return widget


def drag(widget: tl.Timeline, x0: float, x1: float) -> None:
    left = Qt.MouseButton.LeftButton
    widget.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, x0, left, left))
    widget.mouseMoveEvent(
        mouse(QEvent.Type.MouseMove, (x0 + x1) / 2, Qt.MouseButton.NoButton, left)
    )
    widget.mouseMoveEvent(mouse(QEvent.Type.MouseMove, x1, Qt.MouseButton.NoButton, left))
    widget.mouseReleaseEvent(
        mouse(QEvent.Type.MouseButtonRelease, x1, left, Qt.MouseButton.NoButton)
    )


def test_drag_creates_a_region_and_click_seeks(timeline: tl.Timeline, qtbot) -> None:  # type: ignore[no-untyped-def]
    with qtbot.waitSignal(timeline.regionsChanged) as blocker:
        drag(timeline, 100, 250)  # 2 s .. 5 s
    (region,) = blocker.args[0]
    assert region == pytest.approx((2.0, 5.0), abs=0.05)
    with qtbot.waitSignal(timeline.seekRequested) as seek:
        drag(timeline, 400, 402)  # under the drag threshold: a click
    assert seek.args[0] == pytest.approx(8.0, abs=0.1)
    assert len(timeline.regions) == 1


def test_edge_drag_resizes_and_right_click_deletes(timeline: tl.Timeline, qtbot) -> None:  # type: ignore[no-untyped-def]
    timeline.regions = [(2.0, 5.0)]  # x = 100 .. 250
    with qtbot.waitSignal(timeline.regionsChanged) as blocker:
        drag(timeline, 250, 350)  # grab the end edge, pull it to 7 s
    assert blocker.args[0][0] == pytest.approx((2.0, 7.0), abs=0.05)
    right = Qt.MouseButton.RightButton
    with qtbot.waitSignal(timeline.regionsChanged) as deleted:
        timeline.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, 200, right, right))
    assert deleted.args[0] == [] and timeline.regions == []


def test_paint_and_summary(timeline: tl.Timeline) -> None:
    timeline.set_position(3.0)
    timeline.regions = [(1.0, 2.0)]
    pixmap = timeline.grab()
    assert (
        not pixmap.isNull()
        and "1 I-frames" in timeline.summary()
        and "99 P-frames" in timeline.summary()
    )
    assert tl.Timeline().summary() == "no frames"
