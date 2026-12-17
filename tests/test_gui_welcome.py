"""The welcome window, its example seeder and the first-run rule."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from moshpit_menagerie.core import config as cfg  # noqa: E402
from moshpit_menagerie.core import gallery  # noqa: E402
from moshpit_menagerie.gui import welcome  # noqa: E402
from moshpit_menagerie.gui.app import MainWindow  # noqa: E402
from moshpit_menagerie.gui.gallery_seed import GallerySeeder  # noqa: E402
from moshpit_menagerie.gui.jobs import BACKGROUND_KINDS, JobManager  # noqa: E402
from moshpit_menagerie.gui.theme import Prefs  # noqa: E402
from moshpit_menagerie.gui.ui_state import UiState  # noqa: E402


@pytest.fixture
def seeder(tmp_path: Path, qtbot) -> Iterator[GallerySeeder]:  # type: ignore[no-untyped-def]
    jobs = JobManager()
    yield GallerySeeder(jobs, dest=tmp_path / "gallery", clips=gallery.bundled_clips())
    jobs.shutdown()


@pytest.fixture
def window(tmp_path: Path, seeder: GallerySeeder, qtbot) -> welcome.WelcomeWindow:  # type: ignore[no-untyped-def]
    w = welcome.WelcomeWindow(UiState(tmp_path / "ui_state.json"), seeder)
    qtbot.addWidget(w)
    w.show()
    return w


def test_bundled_clips_ship_with_the_package() -> None:
    assert gallery.bundled_clips() is not None


def test_gallery_jobs_are_background_jobs() -> None:
    assert "gallery" in BACKGROUND_KINDS


def test_first_page_is_the_tutorial_then_one_page_per_effect(
    window: welcome.WelcomeWindow,
) -> None:
    assert window.index == 0 and window.page_count == len(window.modes) + 1
    assert "Export" in window.body.text() and "partner" in window.body.text().lower()
    assert not window.back_button.isEnabled() and window.next_button.isEnabled()
    window.next()
    first = window.modes[0]
    assert window.title.text() != welcome.INTRO_TITLE
    assert window.counter.text() == f"1 of {len(window.modes)}"
    assert window.current_mode() is first


def test_navigation_stops_at_both_ends(window: welcome.WelcomeWindow) -> None:
    window.back()
    assert window.index == 0
    for _ in range(window.page_count + 3):
        window.next()
    assert window.index == window.page_count - 1
    assert not window.next_button.isEnabled() and window.back_button.isEnabled()


def test_arrow_keys_move_between_pages(window: welcome.WelcomeWindow) -> None:
    QTest.keyClick(window, Qt.Key.Key_Right)
    QTest.keyClick(window, Qt.Key.Key_Right)
    assert window.index == 2
    QTest.keyClick(window, Qt.Key.Key_Left)
    assert window.index == 1


def test_an_unrendered_page_says_so_and_fills_in_when_ready(
    window: welcome.WelcomeWindow, seeder: GallerySeeder
) -> None:
    window.show_page(1 + [m.name for m in window.modes].index("bloom"))
    assert window.media.currentWidget() is window.note
    assert "Rendering" in window.note.text()
    video = gallery.video_path(seeder.dest, "bloom")
    video.parent.mkdir(parents=True, exist_ok=True)
    video.write_bytes(b"x")
    seeder.ready.emit("bloom")
    assert window.media.currentWidget() is window.video and window.video.path == video


def test_a_ready_signal_for_another_page_does_not_change_this_one(
    window: welcome.WelcomeWindow, seeder: GallerySeeder
) -> None:
    window.show_page(1)
    window.video.path = None
    seeder.ready.emit("not-the-current-page")
    assert window.media.currentWidget() is window.note


def test_a_failed_example_shows_the_reason(
    window: welcome.WelcomeWindow, seeder: GallerySeeder
) -> None:
    window.show_page(1)
    seeder.failed.emit(window.current_name(), "ffmpeg exploded")
    assert "ffmpeg exploded" in window.note.text() and "Log" in window.note.text()


def test_vector_pages_explain_a_missing_ffedit(
    window: welcome.WelcomeWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(welcome.tools, "find_tool", lambda *a, **k: None)
    names = [m.name for m in window.modes]
    window.show_page(1 + names.index("vortex"))
    assert "ffedit" in window.note.text()


def test_partner_effects_say_they_use_a_second_clip(window: welcome.WelcomeWindow) -> None:
    names = [m.name for m in window.modes]
    window.show_page(1 + names.index("cross_mosh"))
    assert "second clip" in window.body.text()
    window.show_page(1 + names.index("bloom"))
    assert "second clip" not in window.body.text()


def test_do_not_show_on_startup_is_remembered(
    tmp_path: Path, window: welcome.WelcomeWindow
) -> None:
    path = tmp_path / "ui_state.json"
    assert welcome.should_show_on_start(UiState(path))
    window.hide_box.setChecked(True)
    assert not welcome.should_show_on_start(UiState(path))
    window.hide_box.setChecked(False)
    assert welcome.should_show_on_start(UiState(path))


def test_the_checkbox_reflects_the_saved_choice(
    tmp_path: Path,
    seeder: GallerySeeder,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    state = UiState(tmp_path / "s.json")
    state.set_flag(welcome.HIDE_FLAG, True)
    w = welcome.WelcomeWindow(state, seeder)
    qtbot.addWidget(w)
    assert w.hide_box.isChecked()


def test_seeder_renders_in_a_job_and_reports_each_example(
    seeder: GallerySeeder,
    monkeypatch: pytest.MonkeyPatch,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    def fake_seed(dest, clip, partner, modes, **kw):  # type: ignore[no-untyped-def]
        for name in ("original", modes[0].name):
            kw["on_ready"](name)
        kw["on_progress"](1, 2)
        return gallery.SeedResult(rendered=["original", modes[0].name])

    monkeypatch.setattr(gallery, "seed_gallery", fake_seed)
    names: list[str] = []
    seeder.ready.connect(names.append)
    with qtbot.waitSignal(seeder.finished, timeout=15000):
        assert seeder.start()
    qtbot.waitUntil(lambda: len(names) == 2, timeout=5000)
    assert names == ["original", seeder.modes[0].name]
    assert seeder.result is not None and not seeder.start()  # one run per session


def test_seeder_without_sample_clips_does_not_start(tmp_path: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    jobs = JobManager()
    try:
        empty = GallerySeeder(jobs, dest=tmp_path / "g", clips=None)
        empty.clips = None
        with qtbot.waitSignal(empty.finished, timeout=2000):
            assert not empty.start()
    finally:
        jobs.shutdown()


def test_help_menu_opens_the_examples_and_starts_seeding(
    monkeypatch: pytest.MonkeyPatch,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    cfg.set_value("gpu_backend", "cpu")
    started: list[bool] = []
    monkeypatch.setattr(GallerySeeder, "start", lambda self: started.append(True) or True)
    window = MainWindow(Prefs())
    qtbot.addWidget(window)
    labels = [a.text() for a in window.actions()]
    assert any("Examples" in label for label in labels)
    window.show_examples()
    shown = window._help_windows["examples"]
    assert isinstance(shown, welcome.WelcomeWindow) and shown.isVisible() and started
    window.show_examples()
    assert window._help_windows["examples"] is shown  # reopening raises the same window
    window.jobs.cancel_all()
    window.close()
    assert not shown.isVisible()  # closing the app closes its help windows
