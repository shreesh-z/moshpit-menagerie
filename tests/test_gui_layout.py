"""Layout regression tests: sizing against small/scaled screens, overlap, alignment."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QProgressBar, QScrollArea, QWidget  # noqa: E402

from moshpit_menagerie.core import config as cfg  # noqa: E402
from moshpit_menagerie.gui import sizing  # noqa: E402
from moshpit_menagerie.gui.app import MainWindow  # noqa: E402
from moshpit_menagerie.gui.theme import Prefs  # noqa: E402

# Logical desktop sizes: 1080p at 1x, 1920x1200 at 1.25x and at 1.5x, and 1080p at 1.5x.
SCREENS = [(1920, 1080), (1536, 960), (1280, 800), (1280, 720)]


@pytest.fixture
def window(qtbot) -> Iterator[MainWindow]:  # type: ignore[no-untyped-def]
    cfg.set_value("gpu_backend", "cpu")
    prefs = Prefs()
    prefs.set_theme(
        "calm", save=False
    )  # the real, styled sizes (36 px controls), not the bare style
    w = MainWindow(prefs)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    yield w
    w.jobs.cancel_all()
    w.jobs.wait(15000)


@pytest.mark.parametrize("screen", SCREENS)
def test_initial_size_fits_the_screen(screen: tuple[int, int]) -> None:
    width, height = sizing.initial_size(screen)
    assert width <= screen[0] and height <= screen[1]
    assert (width, height) >= sizing.MIN_SIZE or screen < sizing.MIN_SIZE


def test_initial_size_never_exceeds_the_preferred_size_on_a_big_screen() -> None:
    assert sizing.initial_size((3840, 2160)) == sizing.PREFERRED


def test_splitter_sizes_add_up() -> None:
    for total in (960, 1280, 1500, 1920):
        sizes = sizing.splitter_sizes(total)
        assert sum(sizes) == total and all(size > 0 for size in sizes)


@pytest.mark.parametrize("screen", SCREENS)
def test_window_minimum_fits_every_screen(window: MainWindow, screen: tuple[int, int]) -> None:
    hint = window.minimumSizeHint()
    assert hint.width() <= screen[0] and hint.height() <= screen[1] - 80  # panel + title bar


def _overlaps(a: QWidget, b: QWidget) -> bool:
    ra = a.rect().translated(a.mapTo(a.window(), a.rect().topLeft()))
    rb = b.rect().translated(b.mapTo(b.window(), b.rect().topLeft()))
    return ra.intersects(rb)


@pytest.mark.parametrize("size", [(1920, 1080), (1280, 720), (960, 570)])
def test_recipe_panel_scrolls_as_one_region_without_overlaps(
    window: MainWindow, qtbot, size: tuple[int, int]
) -> None:  # type: ignore[no-untyped-def]
    window.resize(*size)
    for mode in ("bloom", "stutter", "pulse", "melt", "bloom", "stutter", "pulse", "melt"):
        window.add_step(mode)  # many steps: the panel must scroll, not the list
    qtbot.wait(50)
    picker = window.picker
    assert not _overlaps(picker.add, picker.random)
    assert not _overlaps(window.step_list, window.form)
    assert not window.step_list.verticalScrollBar().isVisible()  # no scrollbar inside the list
    assert window.step_list.height() >= 8 * 52  # sized to its rows
    scrolls = [w for w in window.findChildren(QScrollArea) if w.verticalScrollBar().isVisible()]
    assert [w.objectName() for w in scrolls] == ["panelScroll"]


def test_settings_rows_share_one_aligned_column(window: MainWindow) -> None:
    left_edges = {
        w.mapTo(window, w.rect().topLeft()).x()
        for w in (window.partner_box, window.seed_box, window.codec_box, window.quality_box)
    }
    assert len(left_edges) == 1  # Partner clip, Seed, Codec and Quality fields line up
    right_edges = {
        w.mapTo(window, w.rect().topRight()).x()
        for w in (window.partner_box, window.codec_box, window.quality_box)
    }
    assert len(right_edges) == 1


def test_empty_form_explains_itself(window: MainWindow) -> None:
    assert window.form.mode_name == "" and window.form._layout.rowCount() == 1


def test_progress_bars_have_a_fixed_height_and_status_is_separate(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    from moshpit_menagerie.gui.jobs import JobTable

    table = JobTable(window.jobs, lambda: False)
    qtbot.addWidget(table)
    table.show()
    job = window.jobs.submit("x", lambda ctx: None)
    qtbot.waitUntil(lambda: job.state.finished, timeout=5000)
    qtbot.waitUntil(lambda: table.state_text(0) == "done", timeout=5000)  # the GUI update is queued
    bar = table.progress_bar(0)
    assert isinstance(bar, QProgressBar) and bar.height() == 24


def _job_table(window: MainWindow, qtbot, width: int):  # type: ignore[no-untyped-def]
    from moshpit_menagerie.gui.jobs import BUTTON_COL, JobTable

    table = JobTable(window.jobs, lambda: False)
    qtbot.addWidget(table)
    table.resize(width, 300)
    table.show()
    job = window.jobs.submit("Inspect tea_pouring.mp4", lambda ctx: None)
    qtbot.waitUntil(lambda: job.state.finished, timeout=5000)
    qtbot.wait(30)
    return table, BUTTON_COL


@pytest.mark.parametrize("width", [700, 1200, 1900])
def test_job_columns_fill_the_table_and_the_bar_follows(
    window: MainWindow,
    qtbot,
    width: int,  # type: ignore[no-untyped-def]
) -> None:
    table, button_col = _job_table(window, qtbot, width)
    columns = [table.columnWidth(c) for c in range(table.columnCount())]
    assert sum(columns) >= table.viewport().width() - 2  # no empty strip beside the last column
    assert not table.horizontalScrollBar().isVisible()
    assert abs(columns[0] - columns[1]) <= 2 and abs(columns[1] - columns[2]) <= 2
    bar = table.progress_bar(0)
    assert bar.width() >= columns[1] - 16  # the bar uses its whole cell


def test_job_bar_grows_when_the_window_grows(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    table, _ = _job_table(window, qtbot, 800)
    small = table.progress_bar(0).width()
    table.resize(1600, 300)
    qtbot.wait(30)
    assert table.progress_bar(0).width() > small + 100


def test_job_cells_do_not_paint_a_dark_block(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    table, button_col = _job_table(window, qtbot, 1000)
    for column in (1, button_col):
        assert table.cellWidget(0, column).objectName() == "jobCell"  # type: ignore[union-attr]


def test_narrow_panels_fit_their_content_at_the_minimum_window(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    window.resize(*sizing.MIN_SIZE)
    qtbot.wait(50)
    panel = window.picker.parentWidget()
    assert window.picker.minimumSizeHint().width() <= window.picker.width()  # tabs not clipped
    assert not window.media.horizontalScrollBar().isVisible()
    assert panel is not None
