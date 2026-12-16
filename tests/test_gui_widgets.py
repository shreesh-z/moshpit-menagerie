from __future__ import annotations

import dataclasses
import stat
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from moshpit_menagerie.core import config as cfg  # noqa: E402
from moshpit_menagerie.core import normalize  # noqa: E402
from moshpit_menagerie.gui import (
    media_bin,  # noqa: E402
    theme,  # noqa: E402
)
from moshpit_menagerie.gui.jobs import JobManager  # noqa: E402
from moshpit_menagerie.gui.media_bin import MediaBin, badge_text  # noqa: E402
from moshpit_menagerie.gui.mode_picker import RANDOMIZERS, ModePicker  # noqa: E402
from moshpit_menagerie.gui.player import NullVideo, PlayerPanel, make_video, timecode  # noqa: E402
from moshpit_menagerie.gui.settings import SettingsWindow, human_size  # noqa: E402
from moshpit_menagerie.modes.base import all_modes  # noqa: E402

# ------------------------------------------------------------------------ themes


def test_the_theme_is_complete() -> None:
    text = theme.stylesheet("calm")
    assert "__" not in text and "QPushButton" in text and "min-height: 36px" in text
    assert "focus" in text  # visible keyboard focus
    assert theme.stylesheet("nonsense") == text  # unknown names fall back
    assert tuple(theme.PALETTES) == cfg.THEMES  # a new palette must also be allowed in config


def test_every_palette_role_is_a_valid_colour_and_the_template_is_fully_filled() -> None:
    from PySide6.QtGui import QColor

    for palette in theme.PALETTES.values():
        tokens = palette.tokens()
        for role, value in tokens.items():
            if value.startswith("#"):
                assert QColor(value).isValid(), (palette.name, role)
        text = theme.stylesheet(palette.name)
        assert "$" not in text  # an unresolved token would have raised, a typo'd one is caught here


def test_painted_widgets_follow_the_active_palette(qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from moshpit_menagerie.gui.timeline import frame_color

    other = dataclasses.replace(theme.CALM, name="other", frame_i="#123456")
    monkeypatch.setitem(theme.PALETTES, "other", other)
    prefs = theme.Prefs()
    prefs.set_theme("other", save=False)
    assert theme.active_palette() is other and prefs.palette is other
    assert frame_color(theme.active_palette(), 0).name() == "#123456"
    prefs.set_theme("calm", save=False)
    assert frame_color(theme.active_palette(), 0).name() == theme.CALM.frame_i


def test_app_font_keeps_the_system_family_and_uses_the_theme_size() -> None:
    font = theme.app_font(theme.CALM)
    assert font.pointSizeF() == theme.CALM.base_pt
    assert theme.stylesheet("calm").count("font-family") == 0  # no family forced by QSS


def test_theme_switches_at_runtime_and_persists(qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    prefs = theme.Prefs()
    seen: list[str] = []
    prefs.themeChanged.connect(seen.append)
    prefs.set_theme("calm")
    app = QApplication.instance()
    assert isinstance(app, QApplication) and app.styleSheet() == theme.stylesheet("calm")
    assert cfg.load_config().theme == "calm" and theme.Prefs().theme == "calm" and seen == ["calm"]
    monkeypatch.setitem(theme.PALETTES, "other", dataclasses.replace(theme.CALM, name="other"))
    prefs.set_theme("other", save=False)
    assert app.styleSheet() == theme.stylesheet("other") and cfg.load_config().theme == "calm"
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
    assert item.text() == "big.mp4\nproxy ✗   full ✗"
    assert not item.data(media_bin.THUMB_ROLE).isNull()
    assert item.data(media_bin.META_ROLE) == "1.0 s · 1280x720 · 25 fps"
    assert item.data(media_bin.PROXY_ROLE) is False and item.data(media_bin.FULL_ROLE) is False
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
    panel.set_partner(clip_b, "holiday.mp4")  # the cached proxy has a hashed name
    assert panel.partner_btn.isEnabled() and "holiday.mp4" in panel.partner_btn.toolTip()
    assert clip_b.name not in panel.partner_btn.toolTip()
    shown: list[str] = []
    panel.showing.connect(shown.append)
    panel.video.seek(1.0)
    panel.partner_btn.click()
    assert panel.view() == "P" and shown[-1] == "P"
    assert panel.partner_btn.isChecked() and not panel.original_btn.isChecked()
    assert panel.position() == pytest.approx(1.0, abs=0.05)
    panel.toggle_ab()  # B returns to the main clip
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
    assert panel.moshed_btn.isChecked() and not panel.original_btn.isChecked()
    panel.toggle_ab()
    assert panel.current == "A" and panel.original_btn.isChecked()
    panel.video.toggle_pause()
    assert panel.video.is_playing() and panel.play.property("iconName") == "pause"
    panel.video.toggle_pause()
    assert panel.play.property("iconName") == "play"
    assert panel.clock.text() == "00:01.58 / 00:04.00"
    assert panel.frame_label.text() == "frame 40 / 100"


def test_segmented_control_enables_only_views_that_exist(qtbot, clip_a: Path, clip_b: Path) -> None:  # type: ignore[no-untyped-def]
    panel = PlayerPanel()
    qtbot.addWidget(panel)
    assert not any(b.isEnabled() for b in (panel.original_btn, panel.moshed_btn, panel.partner_btn))
    panel.set_sources(clip_a, None, show="A")
    assert panel.original_btn.isEnabled() and not panel.moshed_btn.isEnabled()
    panel.set_sources(clip_a, clip_b)
    panel.moshed_btn.click()  # the buttons are the UI for B / P
    assert panel.view() == "B" and panel.moshed_btn.isChecked()
    panel.original_btn.click()
    assert panel.view() == "A" and not panel.moshed_btn.isChecked()
    # every transport tooltip names a shortcut that really is bound in the main window
    assert "(Space)" in panel.play.toolTip() and "(Left)" in panel.back.toolTip()


def test_icons_are_bundled_and_follow_the_palette(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QToolButton

    from moshpit_menagerie.gui import icons

    assert (icons.ICON_DIR / "LICENSE").is_file()
    for svg in icons.ICON_DIR.glob("*.svg"):
        assert not icons.icon(svg.stem).isNull(), svg.name
    button = QToolButton()
    qtbot.addWidget(button)
    icons.set_icon(button, "play")
    first = button.icon().pixmap(20, 20).toImage().pixelColor(10, 10)
    other = __import__("dataclasses").replace(theme.CALM, text="#ff0000")
    button.setIcon(icons.icon("play", other))
    assert button.icon().pixmap(20, 20).toImage() != icons.icon("play").pixmap(20, 20).toImage()
    assert first.isValid()


def test_seekbar_moves_the_video(qtbot, clip_a: Path) -> None:  # type: ignore[no-untyped-def]
    panel = PlayerPanel()
    qtbot.addWidget(panel)
    panel.set_sources(clip_a, None)
    panel.seekbar.setValue(500)
    panel.seekbar.sliderPressed.emit()
    panel.seekbar.sliderReleased.emit()
    assert panel.position() == pytest.approx(2.0, abs=0.05)


# ------------------------------------------------------------------- mode picker


def test_chooser_groups_modes_and_shows_display_names_and_descriptions(qtbot) -> None:  # type: ignore[no-untyped-def]
    from moshpit_menagerie.gui.naming import display_name, looks_like
    from moshpit_menagerie.gui.step_chooser import DESC_ROLE, HEADER_ROLE, KEY_ROLE

    picker = ModePicker()
    qtbot.addWidget(picker)
    chooser = picker.chooser
    chooser.populate()
    headers = [
        chooser.list.item(i).text().lower()
        for i in range(chooser.list.count())
        if chooser.list.item(i).data(HEADER_ROLE)
    ]
    assert headers == ["classic", "vector", "transfer"]
    assert set(chooser.visible_modes()) == {m.name for m in all_modes()}
    for i in range(chooser.list.count()):
        item = chooser.list.item(i)
        if item.data(KEY_ROLE):
            mode = next(m for m in all_modes() if m.name == item.data(KEY_ROLE))
            assert item.text() == display_name(mode.name) and item.data(DESC_ROLE) == looks_like(
                mode
            )
    assert display_name("hold_and_bleed") == "Hold and bleed"
    assert looks_like(next(m for m in all_modes() if m.name == "bloom")).endswith(".")


def test_chooser_search_filters_and_hides_empty_groups(qtbot) -> None:  # type: ignore[no-untyped-def]
    picker = ModePicker()
    qtbot.addWidget(picker)
    chooser = picker.chooser
    chooser.populate()
    chooser.search.setText("hold and")
    assert chooser.visible_modes() == ["hold_and_bleed"]
    chooser.search.setText("vi")  # only names are searched: a description with "vi" is not a match
    assert chooser.visible_modes() and all(
        "vi" in name.replace("_", " ") for name in chooser.visible_modes()
    )
    assert "inertia" not in chooser.visible_modes() and "viscous" in chooser.visible_modes()
    chooser.search.setText("zzzz-nothing")
    assert chooser.visible_modes() == []
    chooser.search.setText("")
    assert len(chooser.visible_modes()) > 10


def test_chooser_disables_modes_that_cannot_run(qtbot) -> None:  # type: ignore[no-untyped-def]
    from moshpit_menagerie.gui.step_chooser import KEY_ROLE, NEEDS_FFEDIT

    picker = ModePicker(lambda: ("classic",))  # no ffedit
    qtbot.addWidget(picker)
    picker.chooser.populate()
    states = {}
    for i in range(picker.chooser.list.count()):
        item = picker.chooser.list.item(i)
        if item.data(KEY_ROLE):
            states[item.data(KEY_ROLE)] = (
                bool(item.flags() & Qt.ItemFlag.ItemIsEnabled),
                item.toolTip(),
            )
    assert states["bloom"][0] and not states["vortex"][0] and states["vortex"][1] == NEEDS_FFEDIT
    picker.chooser.search.setText("vortex")
    with qtbot.assertNotEmitted(picker.modeChosen):
        picker.chooser._choose()  # a disabled row cannot be chosen


def test_picker_emits_the_right_signals(qtbot) -> None:  # type: ignore[no-untyped-def]
    picker = ModePicker()
    qtbot.addWidget(picker)
    picker.chooser.populate()
    picker.chooser.search.setText("bloom")
    with qtbot.waitSignal(picker.modeChosen) as mode:
        picker.chooser._choose()
    assert mode.args == ["bloom"]
    assert list(picker.random_actions) == list(RANDOMIZERS)
    with qtbot.waitSignal(picker.randomChosen) as rnd:
        picker.random_actions["markov"].trigger()
    assert rnd.args == ["markov"]


def test_choosing_in_the_popup_adds_one_step_with_one_click(qtbot) -> None:  # type: ignore[no-untyped-def]
    picker = ModePicker()
    qtbot.addWidget(picker)
    picker.resize(400, 60)
    picker.show()
    picker.open_chooser()
    added: list[str] = []
    picker.modeChosen.connect(added.append)
    chooser = picker.chooser
    chooser.search.setText("bloom")
    first = next(
        chooser.list.item(i)
        for i in range(chooser.list.count())
        if not chooser.list.item(i).isHidden()
        and chooser.list.item(i).data(Qt.ItemDataRole.UserRole)
    )
    rect = chooser.list.visualItemRect(first)
    qtbot.mouseClick(chooser.list.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert added == ["bloom"] and not chooser.isVisible()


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


# ------------------------------------------------------- splitter and job table focus


def test_splitter_handle_lights_up_on_hover(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtWidgets import QLabel

    from moshpit_menagerie.gui.splitter import ThinSplitter

    splitter = ThinSplitter(Qt.Orientation.Horizontal)
    splitter.addWidget(QLabel("a"))
    splitter.addWidget(QLabel("b"))
    qtbot.addWidget(splitter)
    splitter.resize(300, 100)
    splitter.show()
    handle = splitter.handle(1)

    def line_colour() -> str:
        image = handle.grab().toImage()
        return image.pixelColor(handle.width() // 2, 50).name()

    assert line_colour() == theme.CALM.border
    point = QPointF(5, 50)
    handle.enterEvent(QEnterEvent(point, point, point))
    assert line_colour() == theme.CALM.accent
    handle.leaveEvent(QEvent(QEvent.Type.Leave))
    assert line_colour() == theme.CALM.border


def test_job_table_tab_stops_are_only_visible_buttons(qtbot) -> None:  # type: ignore[no-untyped-def]
    from moshpit_menagerie.gui.jobs import JobTable

    manager = JobManager()
    table = JobTable(manager, lambda: False)
    qtbot.addWidget(table)
    assert not table.tabKeyNavigation()  # Tab does not walk cell by cell
    job = manager.submit("x", lambda ctx: 1, kind="preview")
    qtbot.waitUntil(lambda: job.state.finished, timeout=10000)
    qtbot.waitUntil(lambda: table.state_text(0) == "done", timeout=10000)
    assert table.progress_bar(0).focusPolicy() == Qt.FocusPolicy.NoFocus
    cell = table.cellWidget(0, 1)
    assert cell is not None and cell.focusPolicy() == Qt.FocusPolicy.NoFocus
    manager.shutdown()


def test_search_ranks_prefix_matches_before_substring_matches() -> None:
    from moshpit_menagerie.gui.step_chooser import name_rank

    assert name_rank("hold", "hold_and_bleed") == 0
    assert name_rank("bleed", "hold_and_bleed") == 1  # a word starts with it
    assert name_rank("old", "hold_and_bleed") == 2  # merely contained
    assert name_rank("hold and", "hold_and_bleed") == 0  # underscores read as spaces
    assert name_rank("xyz", "hold_and_bleed") is None
    assert name_rank("", "anything") == 0


def test_arrow_keys_in_the_search_box_move_one_row_per_press(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtTest import QTest

    picker = ModePicker()
    qtbot.addWidget(picker)
    picker.resize(400, 60)
    picker.show()
    picker.open_chooser()
    chooser = picker.chooser
    names = chooser.visible_modes()
    assert chooser.list.currentItem().data(Qt.ItemDataRole.UserRole) == names[0]
    QTest.keyClick(chooser.search, Qt.Key.Key_Down)  # press + release (+ shortcut override)
    assert chooser.list.currentItem().data(Qt.ItemDataRole.UserRole) == names[1]
    QTest.keyClick(chooser.search, Qt.Key.Key_Down)
    assert chooser.list.currentItem().data(Qt.ItemDataRole.UserRole) == names[2]
    QTest.keyClick(chooser.search, Qt.Key.Key_Up)
    assert chooser.list.currentItem().data(Qt.ItemDataRole.UserRole) == names[1]


def test_chooser_popup_stays_inside_the_screen(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtWidgets import QPushButton

    from moshpit_menagerie.gui.step_chooser import StepChooser

    anchor = QPushButton("Add step")
    qtbot.addWidget(anchor)
    anchor.resize(200, 40)
    area = anchor.screen().availableGeometry()
    chooser = StepChooser(lambda: ("classic",))
    qtbot.addWidget(chooser)
    for x, y in ((area.right() - 100, area.top() + 50), (area.left() + 5, area.bottom() - 60)):
        anchor.move(x, y)  # near the right edge, and near the bottom edge
        anchor.show()
        chooser.open_below(anchor)
        box = chooser.geometry()
        assert area.contains(box), (box, area)
        chooser.hide()


def test_group_headers_are_distinct_rows(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtGui import QImage

    from moshpit_menagerie.gui.step_chooser import HEADER_ROLE

    picker = ModePicker()
    qtbot.addWidget(picker)
    picker.chooser.resize(440, 800)
    picker.chooser.populate()
    picker.chooser.show()
    headers = [
        picker.chooser.list.item(i)
        for i in range(picker.chooser.list.count())
        if picker.chooser.list.item(i).data(HEADER_ROLE)
    ]
    assert len(headers) == 3 and not any(h.flags() & Qt.ItemFlag.ItemIsSelectable for h in headers)
    image: QImage = picker.chooser.list.viewport().grab().toImage()
    second = picker.chooser.list.visualItemRect(headers[1])
    x = second.center().x()
    column = {image.pixelColor(x, second.top() + dy).name() for dy in range(0, 8)}
    assert len(column) > 1  # a separator line is drawn above the group, not just background


# ------------------------------------------------------------ phase D: empty states


def test_timeline_ruler_helpers() -> None:
    from moshpit_menagerie.gui import timeline as tl

    assert tl.nice_step(10.0, 800) == 1  # 80 px per second
    assert tl.nice_step(10.0, 200) == 5  # labels would crowd: coarser step
    assert tl.nice_step(3600.0, 400) == 1800
    ticks = tl.ruler_ticks(10.0, 800)
    assert ticks[0] == (0.0, True) and sum(1 for _t, major in ticks if major) == 11
    assert len(ticks) == 51  # 4 minor ticks between labels
    assert tl.tick_label(3, 1) == "3s" and tl.tick_label(72, 10) == "1:12"
    assert tl.tick_label(0.5, 0.5) == "0.5s"
    assert tl.format_time(83.4) == "01:23.40"
    types = np.array([0, 1, 1, 2], dtype=np.uint8)
    assert tl.frame_at(types, 0.0, 4.0) == (0, 0) and tl.frame_at(types, 3.9, 4.0) == (3, 2)
    assert tl.frame_at(types, 99.0, 4.0) == (3, 2)  # clamped
    assert tl.frame_at(np.zeros(0, dtype=np.uint8), 1.0, 4.0) is None


def test_timeline_hover_readout_keys_and_painting(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtTest import QTest

    from moshpit_menagerie.gui.timeline import Timeline

    timeline = Timeline()
    qtbot.addWidget(timeline)
    timeline.resize(400, 120)
    timeline.show()
    timeline.grab()  # the empty state paints without a clip
    timeline.set_frames(np.array([0] + [1] * 99, dtype=np.uint8), 4.0)
    timeline.set_regions([(1.0, 2.0)])
    assert timeline.readout_at(0) == "00:00.00  ·  frame 0  ·  I-frame"
    assert timeline.readout_at(200) == "00:02.00  ·  frame 50  ·  P-frame"
    move = QMouseEvent(
        QEvent.Type.MouseMove, QPointF(150, 60), QPointF(150, 60),
        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
    )  # fmt: skip
    timeline.mouseMoveEvent(move)
    assert timeline._hover_x == 150
    timeline.grab()  # ruler, regions with grab bars, hover label, playhead handle, legend
    timeline.leaveEvent(QEvent(QEvent.Type.Leave))
    assert timeline._hover_x is None
    seeks: list[float] = []
    timeline.seekRequested.connect(seeks.append)
    QTest.keyClick(timeline, Qt.Key.Key_End)
    QTest.keyClick(timeline, Qt.Key.Key_Home)
    assert seeks == [4.0, 0.0]


def test_player_shows_an_empty_state_until_a_clip_is_loaded(qtbot, clip_a: Path) -> None:  # type: ignore[no-untyped-def]
    panel = PlayerPanel()
    qtbot.addWidget(panel)
    assert panel.stack.currentIndex() == 0 and not panel.play.isEnabled()
    assert "Drop a video here" in panel.empty.title.text()
    panel.empty.set_preparing("holiday.mp4")
    assert "holiday.mp4" in panel.empty.title.text() and panel.empty.button.isHidden()
    panel.empty.set_preparing(None)
    opened: list[bool] = []
    panel.empty.openRequested.connect(lambda: opened.append(True))
    panel.empty.button.click()
    assert opened == [True]
    panel.set_sources(clip_a, None, show="A")
    assert panel.stack.currentIndex() == 1 and panel.play.isEnabled()
    panel.set_sources(None, None)  # the next clip is being prepared: keep the player up
    assert panel.stack.currentIndex() == 1


def test_drop_on_the_empty_state_is_accepted(qtbot, clip_a: Path) -> None:  # type: ignore[no-untyped-def]
    panel = PlayerPanel()
    qtbot.addWidget(panel)
    panel.resize(500, 400)
    panel.show()
    got: list[list[Path]] = []
    panel.empty.filesDropped.connect(got.append)
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(clip_a))])
    point = QPointF(20, 20).toPoint()
    event = QDropEvent(
        QPointF(point), Qt.DropAction.CopyAction, data,
        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
    )  # fmt: skip
    panel.empty.dropEvent(event)
    assert got == [[clip_a]]


def test_media_bin_remove_markers_and_empty_drop_zone(
    media: MediaBin, clip_a: Path, clip_b: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtTest import QTest

    media.resize(300, 400)
    media.show()
    media.grab()  # an empty bin paints its dashed drop zone
    media.add_file(clip_a)
    media.add_file(clip_b)
    qtbot.waitUntil(
        lambda: "…" not in media.item(0).text() and "…" not in media.item(1).text(), timeout=20000
    )
    a, b = clip_a.resolve(), clip_b.resolve()
    media.set_markers(a, b)
    assert media.role_of(a) == "SOURCE" and media.role_of(b) == "PARTNER"
    media.set_markers(a, a)
    assert media.role_of(a) == "SOURCE + PARTNER"
    media.grab()  # tiles with thumbnails, chips and role tags paint
    removed: list[list[Path]] = []
    media.filesRemoved.connect(removed.append)
    media.setCurrentRow(0)
    QTest.keyClick(media, Qt.Key.Key_Delete)
    assert removed == [[a]] and media.paths() == [b] and clip_a.exists()  # the file is untouched
    assert not media.remove_file(a)  # already gone


def test_tiles_have_a_width_independent_of_the_scrollbar(
    media: MediaBin, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    media.resize(300, 120)  # shorter than one tile: a vertical scrollbar will want to appear
    media.show()
    media.add_file(clip_a)
    width = media.tile_width()
    qtbot.wait(50)
    assert media.tile_width() == width  # no relayout feedback loop


def test_player_clear_returns_to_the_empty_state(qtbot, clip_a: Path, clip_b: Path) -> None:  # type: ignore[no-untyped-def]
    panel = PlayerPanel()
    qtbot.addWidget(panel)
    panel.set_sources(clip_a, clip_b, show="B")
    panel.set_partner(clip_b)
    panel.video.seek(1.0)
    panel.clear()
    assert panel.stack.currentIndex() == 0 and panel.view() == "A"
    assert panel.a is None and panel.b is None and panel.partner is None
    assert panel.video.duration() == 0 and panel.clock.text() == "00:00.00 / 00:00.00"
    assert not panel.play.isEnabled() and panel.frame_label.text() == "frame 0 / 0"
