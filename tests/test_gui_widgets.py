from __future__ import annotations

import stat
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from moshpit_menagerie.core import config as cfg  # noqa: E402
from moshpit_menagerie.core import normalize  # noqa: E402
from moshpit_menagerie.gui import theme  # noqa: E402
from moshpit_menagerie.gui.jobs import JobManager  # noqa: E402
from moshpit_menagerie.gui.media_bin import MediaBin, badge_text  # noqa: E402
from moshpit_menagerie.gui.mode_picker import RANDOMIZERS, ModePicker  # noqa: E402
from moshpit_menagerie.gui.player import NullVideo, PlayerPanel, make_video, timecode  # noqa: E402
from moshpit_menagerie.gui.settings import SettingsWindow, human_size  # noqa: E402
from moshpit_menagerie.modes.base import all_modes  # noqa: E402

# ------------------------------------------------------------------------ themes


def test_both_themes_are_complete_and_distinct() -> None:
    loud, calm = theme.stylesheet("loud"), theme.stylesheet("calm")
    for text in (loud, calm):
        assert "__" not in text and "QPushButton" in text and "min-height: 36px" in text
        assert "focus" in text  # visible keyboard focus
    assert loud != calm and "#ff2d95" in loud and "#ff2d95" not in calm
    assert theme.stylesheet("nonsense") == loud


def test_theme_switches_at_runtime_and_persists(qtbot) -> None:  # type: ignore[no-untyped-def]
    prefs = theme.Prefs()
    seen: list[str] = []
    prefs.themeChanged.connect(seen.append)
    prefs.set_theme("calm")
    app = QApplication.instance()
    assert isinstance(app, QApplication) and app.styleSheet() == theme.stylesheet("calm")
    assert cfg.load_config().theme == "calm" and theme.Prefs().theme == "calm" and seen == ["calm"]
    prefs.set_theme("loud", save=False)
    assert app.styleSheet() == theme.stylesheet("loud") and cfg.load_config().theme == "calm"
    with pytest.raises(cfg.ConfigError, match="Unknown theme"):
        prefs.set_theme("neon")


def test_reduce_motion_is_a_persisted_pref(qtbot) -> None:  # type: ignore[no-untyped-def]
    prefs = theme.Prefs()
    assert prefs.reduce_motion is False
    with qtbot.waitSignal(prefs.reduceMotionChanged):
        prefs.set_reduce_motion(True)
    assert theme.Prefs().reduce_motion is True and cfg.get_value("reduce_motion") == "true"
    with pytest.raises(cfg.ConfigError):
        cfg.set_value("reduce_motion", "maybe")
    with pytest.raises(cfg.ConfigError):
        cfg.set_value("theme", "neon")


# ---------------------------------------------------------------------- settings


def fake_ffglitch(directory: Path, names: tuple[str, ...]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        exe = directory / name
        exe.write_text(f"#!/bin/sh\necho '{name} fake'\n")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return directory


def test_settings_shows_live_tool_checks(qtbot, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    window = SettingsWindow(theme.Prefs())
    qtbot.addWidget(window)
    window.ffglitch.setText(str(fake_ffglitch(tmp_path / "ff", ("ffgac", "ffedit"))))
    marks = {name: label.text() for name, label in window.tool_marks.items()}
    assert marks["ffgac"].startswith("✓") and marks["ffedit"].startswith("✓")
    assert marks["fflive"].startswith("✗") and not window.all_tools_found()
    fake_ffglitch(tmp_path / "ff", ("fflive",))
    window.ffglitch.setText(str(tmp_path / "ff") + "/")  # retyped: re-checked on every edit
    assert window.all_tools_found()


def test_settings_save_writes_the_same_config_file_as_the_cli(qtbot, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    prefs = theme.Prefs()
    window = SettingsWindow(prefs)
    qtbot.addWidget(window)
    messages: list[str] = []
    window.status.connect(messages.append)
    window.ffglitch.setText(str(tmp_path / "ffglitch"))
    window.backend.setCurrentText("cpu")
    window.cache_dir.setText(str(tmp_path / "cache"))
    window.theme.setCurrentText("calm")
    window.reduce.setChecked(True)
    with qtbot.waitSignal(window.saved):
        window.save_button.click()
    config = cfg.load_config()
    assert (config.ffglitch_dir, config.gpu_backend, config.cache_dir) == (
        str(tmp_path / "ffglitch"), "cpu", str(tmp_path / "cache"))  # fmt: skip
    assert (
        config.theme == "calm"
        and config.reduce_motion == "true"
        and messages[-1] == "Settings saved."
    )


def test_clear_cache_needs_two_clicks_and_no_modal(qtbot, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    cache = tmp_path / "cache"
    (cache / "previews").mkdir(parents=True)
    (cache / "previews" / "f").write_bytes(b"1234")
    (cache / "mine").mkdir()  # not ours: must survive
    (cache / "mine" / "keep.txt").write_text("precious")
    window = SettingsWindow(theme.Prefs())
    qtbot.addWidget(window)
    window.cache_dir.setText(str(cache))
    assert "4 B" in window.cache_info.text()
    window.clear_button.click()
    assert cache.exists() and "again" in window.clear_button.text()
    window.clear_button.click()
    assert not (cache / "previews").exists() and (cache / "mine" / "keep.txt").exists()
    assert window.clear_button.text() == "Clear cache"
    assert (
        human_size(1536) == "1.5 KB"
        and human_size(5 * 1024**3) == "5.0 GB"
        and human_size(7) == "7 B"
    )


def test_gpu_device_choices_come_from_enumeration(qtbot) -> None:  # type: ignore[no-untyped-def]
    window = SettingsWindow(theme.Prefs())
    qtbot.addWidget(window)
    assert window.device.itemData(0) == "" and window.device.count() >= 1
    assert [window.backend.itemText(i) for i in range(window.backend.count())] == list(
        cfg.GPU_BACKENDS
    )


# ---------------------------------------------------------------------- media bin


@pytest.fixture
def media(qtbot):  # type: ignore[no-untyped-def]
    manager = JobManager(threads=2)
    cfg.set_value("gpu_backend", "cpu")
    widget = MediaBin(manager, lambda: None)
    qtbot.addWidget(widget)
    yield widget
    manager.cancel_all()
    manager.wait(5000)


def test_badge_text() -> None:
    p = Path("/x/clip.mp4")
    assert badge_text(p, None, None) == "clip.mp4\nproxy …   full …"
    assert badge_text(p, True, False) == "clip.mp4\nproxy ✓   full ✗"


def test_adding_a_clip_gets_a_thumbnail_and_cache_badges(
    media: MediaBin, tmp_path: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    from conftest import make_clip

    clip = make_clip(tmp_path / "big.mp4", seconds=1, size="1280x720")  # taller than the 480p proxy
    assert media.add_file(clip) and not media.add_file(clip)  # duplicates are ignored
    item = media.item(0)
    qtbot.waitUntil(lambda: "…" not in item.text(), timeout=20000)
    assert item.text() == "big.mp4\nproxy ✗   full ✗" and not item.icon().isNull()
    normalize.normalize(clip, proxy=True)  # now the proxy exists, the full version does not
    media.refresh(clip.resolve())
    qtbot.waitUntil(lambda: "proxy ✓" in item.text(), timeout=30000)
    assert "full ✗" in item.text()


def test_a_small_clip_shares_one_cache_entry_for_proxy_and_full(
    media: MediaBin, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    normalize.normalize(clip_a, proxy=True)  # 320x240 is below 480p: proxy and full are identical
    media.add_file(clip_a)
    qtbot.waitUntil(lambda: "…" not in media.item(0).text(), timeout=20000)
    assert media.item(0).text() == "a.mp4\nproxy ✓   full ✓"


def test_unreadable_and_missing_files_do_not_crash(media: MediaBin, tmp_path: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    messages: list[str] = []
    media.message.connect(messages.append)
    assert not media.add_file(tmp_path / "nope.mp4") and "not a file" in messages[0]
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"not a video")
    assert media.add_file(junk)
    qtbot.waitUntil(lambda: "(unreadable)" in media.item(0).text(), timeout=20000)
    assert any("Could not read junk.mp4" in m for m in messages)


def test_dropping_files_adds_them_and_items_drag_out_as_urls(
    media: MediaBin, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(clip_a)), QUrl("https://example.com/x.mp4")])
    event = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)  # fmt: skip
    media.dropEvent(event)
    assert media.paths() == [clip_a.resolve()]
    out = media.mimeData([media.item(0)])
    assert [u.toLocalFile() for u in out.urls()] == [str(clip_a.resolve())]
    with qtbot.waitSignal(media.fileActivated) as blocker:
        media.itemActivated.emit(media.item(0))
    assert blocker.args[0] == clip_a.resolve()


def test_outside_drag_is_accepted_through_the_real_event_path(
    media: MediaBin, clip_a: Path
) -> None:
    """Qt sends drags to the viewport; a view-mode setter used to leave it rejecting them."""
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(clip_a))])
    point, copy = QPointF(5, 5).toPoint(), Qt.DropAction.CopyAction
    buttons, mods = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    enter = QDragEnterEvent(point, copy, data, buttons, mods)
    move = QDragMoveEvent(point, copy, data, buttons, mods)
    drop = QDropEvent(QPointF(point), copy, data, buttons, mods)
    for event in (enter, move, drop):
        QApplication.sendEvent(media.viewport(), event)
        assert event.isAccepted(), type(event).__name__
    assert media.paths() == [clip_a.resolve()]


# ------------------------------------------------------------------------ player


def test_timecode() -> None:
    assert timecode(83.4) == "01:23.40" and timecode(-1) == "00:00.00"


def test_without_mpv_a_null_video_explains_why(qtbot) -> None:  # type: ignore[no-untyped-def]
    video = make_video()
    qtbot.addWidget(video)
    assert isinstance(video, NullVideo) and "MOSHPIT_MENAGERIE_NO_MPV" in video.reason


def test_partner_view_switches_to_the_partner_and_back(qtbot, clip_a: Path, clip_b: Path) -> None:  # type: ignore[no-untyped-def]
    panel = PlayerPanel()
    qtbot.addWidget(panel)
    panel.set_sources(clip_a, None, show="A")
    assert not panel.partner_btn.isEnabled()  # no partner yet
    panel.toggle_partner()
    assert panel.view() == "A"
    panel.set_partner(clip_b)
    assert panel.partner_btn.isEnabled() and panel.partner_btn.text() == "Show partner clip"
    shown: list[str] = []
    panel.showing.connect(shown.append)
    panel.video.seek(1.0)
    panel.partner_btn.click()
    assert panel.view() == "P" and shown[-1] == "P" and "partner" in panel.caption.text().lower()
    assert panel.partner_btn.isChecked() and panel.partner_btn.text() == "Show main clip"
    assert panel.position() == pytest.approx(1.0, abs=0.05)
    panel.toggle_ab()  # the A/B button returns to the main clip
    assert panel.view() == "A" and not panel.partner_btn.isChecked()
    panel.toggle_partner()
    panel.set_sources(clip_a, clip_b, show="B")  # a fresh preview leaves the partner view
    assert panel.view() == "B"
    panel.toggle_partner()
    panel.set_partner(None)
    assert panel.view() == "B" and not panel.partner_btn.isEnabled()


def test_ab_toggle_keeps_the_playhead_and_steps_by_frame(qtbot, clip_a: Path, clip_b: Path) -> None:  # type: ignore[no-untyped-def]
    panel = PlayerPanel()
    qtbot.addWidget(panel)
    panel.toggle_ab()  # nothing loaded: stays on A
    assert panel.current == "A"
    panel.set_sources(clip_a, None, show="A")
    assert panel.video.duration() == pytest.approx(4.0, abs=0.1)
    panel.video.seek(1.5)
    panel.video.step(2)  # two frames at 25 fps
    assert panel.position() == pytest.approx(1.58, abs=0.001)
    shown: list[str] = []
    panel.showing.connect(shown.append)
    panel.set_sources(clip_a, clip_b)  # a new B arrives: keep looking at A, keep the position
    assert panel.current == "A" and panel.position() == pytest.approx(1.58, abs=0.001)
    panel.toggle_ab()
    assert (
        panel.current == "B"
        and shown[-1] == "B"
        and panel.position() == pytest.approx(1.58, abs=0.001)
    )
    assert panel.ab.text().startswith("B") and panel.ab.isChecked()
    panel.toggle_ab()
    assert panel.current == "A" and panel.ab.text().startswith("A")
    panel.video.toggle_pause()
    assert panel.video.is_playing() and panel.play.text() == "⏸"
    panel.video.toggle_pause()
    assert panel.play.text() == "▶"
    assert panel.clock.text() == "00:01.58 / 00:04.00"


def test_seekbar_moves_the_video(qtbot, clip_a: Path) -> None:  # type: ignore[no-untyped-def]
    panel = PlayerPanel()
    qtbot.addWidget(panel)
    panel.set_sources(clip_a, None)
    panel.seekbar.setValue(500)
    panel.seekbar.sliderPressed.emit()
    panel.seekbar.sliderReleased.emit()
    assert panel.position() == pytest.approx(2.0, abs=0.05)


# ------------------------------------------------------------------- mode picker


def test_picker_lists_modes_by_category_with_docstring_tooltips(qtbot) -> None:  # type: ignore[no-untyped-def]
    picker = ModePicker()
    qtbot.addWidget(picker)
    for category in ("classic", "vector", "transfer"):
        picker.select_category(category)
        listed = {picker.list.item(i).data(0x0100) for i in range(picker.list.count())}
        assert listed == {m.name for m in all_modes() if m.category == category}
    picker.select_category("classic")
    assert (
        "What it looks like" in picker.list.item(0).toolTip()
        or "looks like" in picker.list.item(0).toolTip()
    )
    picker.select_category("random")
    assert [picker.list.item(i).data(0x0100) for i in range(picker.list.count())] == list(
        RANDOMIZERS
    )
    assert picker.add.text() == "Roll"


def test_picker_emits_the_right_signal(qtbot) -> None:  # type: ignore[no-untyped-def]
    picker = ModePicker()
    qtbot.addWidget(picker)
    picker.select_category("vector")
    picker.list.setCurrentRow(0)
    with qtbot.waitSignal(picker.modeChosen) as mode:
        picker.add.click()
    assert mode.args[0] == picker.list.item(0).data(0x0100)
    picker.select_category("random")
    picker.list.setCurrentRow(1)
    with qtbot.waitSignal(picker.randomChosen) as rnd:
        picker.list.itemDoubleClicked.emit(picker.list.item(1))
    assert rnd.args[0] == "markov"


# ------------------------------------------------------------------ mpv embedding and recovery


class _FakePlayer:
    """Stands in for libmpv; ``dead`` makes every call fail like a shut-down core."""

    def __init__(self) -> None:
        self.dead = False
        self._pause = True
        self.seeks: list[float] = []
        self.loaded: list[str] = []

    def _check(self) -> None:
        if self.dead:
            raise SystemError("Error running mpv command", -12)

    @property
    def pause(self) -> bool:
        self._check()
        return self._pause

    @pause.setter
    def pause(self, value: bool) -> None:
        self._check()
        self._pause = value

    def seek(self, seconds: float, **_kw: object) -> None:
        self._check()
        self.seeks.append(seconds)

    def loadfile(self, path: str, **_kw: object) -> None:
        self._check()
        self.loaded.append(path)

    def terminate(self) -> None:
        self.dead = True


def _mpv_video(monkeypatch, tmp_path: Path):  # type: ignore[no-untyped-def]
    from moshpit_menagerie.gui import player

    video = player.MpvVideo()
    first, second = _FakePlayer(), _FakePlayer()
    players = iter([first, second])

    def ensure() -> _FakePlayer:
        if video._mpv is None:
            video._mpv = next(players)
        return video._mpv  # type: ignore[no-any-return]

    monkeypatch.setattr(video, "_ensure", ensure)
    monkeypatch.setattr(player, "probe", lambda _p: type("I", (), {"fps": 25})())
    clip = tmp_path / "c.mp4"
    clip.write_bytes(b"x")
    return video, first, second, clip


def test_embed_options_force_x11_only_under_a_wayland_session() -> None:
    from moshpit_menagerie.gui.player import embed_options

    assert embed_options({"WAYLAND_DISPLAY": "wayland-1"}) == {"gpu_context": "x11egl"}
    assert embed_options({"DISPLAY": ":0"}) == {}


def test_closing_the_mpv_window_then_seeking_restarts_the_player(
    monkeypatch,
    tmp_path: Path,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    video, first, second, clip = _mpv_video(monkeypatch, tmp_path)
    errors: list[str] = []
    video.errorOccurred.connect(errors.append)
    video.load(clip)
    first.dead = True  # the user closed the separate mpv window
    video.seek(3.0)  # used to raise SystemError out of a Qt slot
    assert video._mpv is second and second.loaded == [str(clip)]
    assert errors and "restarted" in errors[0]


def test_play_after_the_player_died_reloads_the_clip_playing(
    monkeypatch,
    tmp_path: Path,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    video, first, second, clip = _mpv_video(monkeypatch, tmp_path)
    video.load(clip)
    first.dead = True
    video.toggle_pause()
    assert video._mpv is second and second._pause is False  # reloaded and playing


def test_calls_before_any_clip_is_loaded_do_nothing(
    monkeypatch,
    tmp_path: Path,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    video, *_ = _mpv_video(monkeypatch, tmp_path)
    video.seek(1.0)
    video.toggle_pause()
    assert video._mpv is None


def test_seekbar_rescales_when_the_run_time_changes_without_a_position_event(qtbot) -> None:  # type: ignore[no-untyped-def]
    from moshpit_menagerie.gui.player import NullVideo, PlayerPanel

    panel = PlayerPanel()
    qtbot.addWidget(panel)
    video = panel.video
    assert isinstance(video, NullVideo)
    video._dur, video._pos = 3.0, 2.0
    video.positionChanged.emit(2.0)
    assert panel.seekbar.value() == 667 and "00:03.00" in panel.clock.text()
    video._dur = 6.0  # B is a longer clip; a paused player sends no position event
    video.durationChanged.emit(6.0)
    assert panel.seekbar.value() == 333 and "00:06.00" in panel.clock.text()
    video._pos = 99.0  # a position past the end cannot push the handle off the bar
    video.durationChanged.emit(6.0)
    assert panel.seekbar.value() == 1000
