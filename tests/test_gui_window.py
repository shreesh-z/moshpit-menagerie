"""The main window end to end: real ffmpeg, real previews, null video widget, no display."""

from __future__ import annotations

import shlex
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent, QGuiApplication, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402
from typer.testing import CliRunner  # noqa: E402

from moshpit_menagerie.cli import app as cli_app  # noqa: E402
from moshpit_menagerie.core import config as cfg  # noqa: E402
from moshpit_menagerie.core import preview  # noqa: E402
from moshpit_menagerie.core.recipe import Recipe  # noqa: E402
from moshpit_menagerie.gui import app as gui_app  # noqa: E402
from moshpit_menagerie.gui.app import MainWindow  # noqa: E402
from moshpit_menagerie.gui.jobs import JobState  # noqa: E402
from moshpit_menagerie.gui.naming import display_name  # noqa: E402
from moshpit_menagerie.gui.step_chooser import StepChooser  # noqa: E402
from moshpit_menagerie.gui.theme import Prefs  # noqa: E402
from moshpit_menagerie.modes.base import get_mode  # noqa: E402

LONG = 90_000  # ms: generous, CI machines are slow


@pytest.fixture
def window(qtbot) -> Iterator[MainWindow]:  # type: ignore[no-untyped-def]
    cfg.set_value("gpu_backend", "cpu")
    w = MainWindow(Prefs())
    w._debounce.setInterval(30)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.activateWindow()
    yield w
    w.jobs.cancel_all()
    w.jobs.wait(15000)


def load(window: MainWindow, qtbot, clip: Path) -> None:  # type: ignore[no-untyped-def]
    window.open_file(clip)
    qtbot.waitUntil(lambda: window.plain_video is not None, timeout=LONG)


def previewed(window: MainWindow, qtbot) -> preview.PreviewResult:  # type: ignore[no-untyped-def]
    """Wait until the current edits have a finished preview."""
    qtbot.waitUntil(
        lambda: not window._debounce.isActive() and not window.jobs.active("preview")
        and window.preview_result is not None, timeout=LONG)  # fmt: skip
    assert window.preview_result is not None
    return window.preview_result


def mouse(
    kind: QEvent.Type, x: float, button: Qt.MouseButton, buttons: Qt.MouseButton
) -> QMouseEvent:
    return QMouseEvent(
        kind, QPointF(x, 20), QPointF(x, 20), button, buttons, Qt.KeyboardModifier.NoModifier
    )


def drag_on_timeline(window: MainWindow, x0: float, x1: float) -> None:
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    t = window.timeline
    t.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, x0, left, left))
    t.mouseMoveEvent(mouse(QEvent.Type.MouseMove, (x0 + x1) / 2, none, left))
    t.mouseMoveEvent(mouse(QEvent.Type.MouseMove, x1, none, left))
    t.mouseReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, x1, left, none))


# ---------------------------------------------------------------- loading and previews


def test_opening_a_clip_prepares_the_proxy_and_shows_its_frames(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    assert window.status_label.text().startswith("Ready")
    load(window, qtbot, clip_a)
    assert window.player.current == "A" and window.player.a == window.plain_video
    assert (
        window.timeline.duration == pytest.approx(4.0, abs=0.1)
        and len(window.timeline.types) == 100
    )
    assert window.timeline.types[0] == 0 and (window.timeline.types[1:] == 1).all()  # one I, then P
    assert window.media.paths() == [clip_a.resolve()]
    assert "is ready" in window.status_label.text() and window.status_label.property("kind") == "ok"
    qtbot.waitUntil(lambda: "proxy ✓" in window.media.item(0).text(), timeout=LONG)


def test_adding_a_step_renders_a_preview_and_switches_to_b(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    result = previewed(window, qtbot)
    assert (
        result.video.is_file() and window.player.current == "B" and window.player.b == result.video
    )
    assert len(window.timeline.types) == 130  # bloom adds 30 frames
    assert "Preview ready" in window.status_label.text()
    window.player.toggle_ab()  # compare with the original: the timeline follows
    assert window.player.current == "A" and len(window.timeline.types) == 100
    window.player.toggle_ab()
    assert len(window.timeline.types) == 130


def test_rapid_edits_collapse_into_one_preview(window: MainWindow, clip_a: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    previewed(window, qtbot)
    before = len([j for j in window.jobs.jobs if j.kind == "preview"])
    field = window.form._fields["repeats"]
    for value in (5, 9, 14, 20, 33, 41):  # six edits, each well inside the debounce window
        field.spin.setValue(value)  # type: ignore[attr-defined]
        qtbot.wait(3)
    previewed(window, qtbot)
    assert len([j for j in window.jobs.jobs if j.kind == "preview"]) == before + 1
    assert window.steps[0].params["repeats"] == 41 and len(window.timeline.types) == 100 + 41


def test_the_latest_edit_wins_over_slower_older_previews(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    previewed(window, qtbot)
    window.steps[0].params["repeats"] = 10
    window.request_preview()
    window.steps[0].params["repeats"] = 60
    window.request_preview()
    qtbot.waitUntil(lambda: not window.jobs.active("preview"), timeout=LONG)
    qtbot.wait(100)
    assert window.preview_result is not None
    assert len(preview.frame_types(window.preview_result.m4v)) == 100 + 60  # type: ignore[arg-type]
    assert [j.state for j in window.jobs.jobs if j.kind == "preview"][-1] is JobState.DONE


def test_dragging_on_the_timeline_limits_the_step_to_a_region(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.on_timeline_regions([(1.0, 2.0)])  # no step yet: nothing happens, and it says so
    assert window.timeline.regions == [] and "Add a step first" in window.status_label.text()
    window.add_step("rewind_smear")
    previewed(window, qtbot)
    width = window.timeline.width()
    drag_on_timeline(window, width * 0.25, width * 0.5)  # 1 s .. 2 s of 4 s
    (region,) = window.steps[0].params["regions"]
    assert region == pytest.approx([1.0, 2.0], abs=0.1)
    assert window.form.values()["regions"] == window.steps[0].params["regions"]
    previewed(window, qtbot)


def test_typing_regions_updates_the_timeline(window: MainWindow, clip_a: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("stutter")
    edit = window.form._fields["regions"]
    edit.setText("0.5:1.5, 3:3.5")  # type: ignore[attr-defined]
    edit.editingFinished.emit()  # type: ignore[attr-defined]
    assert window.timeline.regions == [(0.5, 1.5), (3.0, 3.5)]
    assert window.steps[0].params["regions"] == [[0.5, 1.5], [3.0, 3.5]]


def test_step_list_editing(window: MainWindow, clip_a: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    for mode in ("bloom", "stutter", "pulse"):
        window.add_step(mode)
    assert [s.mode for s in window.steps] == ["bloom", "stutter", "pulse"]
    assert window.step_list.currentRow() == 2 and window.form.mode_name == "pulse"
    window.move_step(-1)
    assert [s.mode for s in window.steps] == [
        "bloom",
        "pulse",
        "stutter",
    ] and window.step_list.currentRow() == 1
    window.move_step(-5)  # out of range: ignored
    window.step_list.setCurrentRow(0)
    assert window.form.mode_name == "bloom"
    window.remove_step()
    assert [s.mode for s in window.steps] == [
        "pulse",
        "stutter",
    ] and window.form.mode_name == "pulse"
    window.remove_step()
    window.remove_step()
    assert window.steps == [] and window.form.values() == {}
    window.remove_step()  # nothing left: harmless
    assert window.timeline.regions == []


def test_editing_one_step_does_not_touch_another(window: MainWindow, clip_a: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    window.add_step("pulse")
    window.form._fields["depth"].spin.setValue(9)  # type: ignore[attr-defined]
    window.step_list.setCurrentRow(0)
    assert window.form.values()["repeats"] == 30 and window.steps[1].params["depth"] == 9
    window.step_list.setCurrentRow(1)
    assert window.form.values()["depth"] == 9


# -------------------------------------------------------------------- errors, not modals


def test_problems_go_to_the_status_line_never_into_a_modal(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    window.add_step("bloom")
    window.render_full()  # no clip yet
    assert (
        window.status_label.property("kind") == "error"
        and "Nothing to export" in window.status_label.text()
    )
    window.copy_cli()
    window.save_recipe_dialog()
    window.open_mutate()
    window.run_randomizer("dice")
    assert "Open a clip first" in window.status_label.text()
    load(window, qtbot, clip_a)
    window.add_step("transfer")  # needs a source clip: the preview waits instead of failing
    qtbot.waitUntil(
        lambda: (
            window.status_label.property("kind") == "error"
            and "needs a partner clip" in window.status_label.text()
        ),
        timeout=LONG,
    )
    assert not [j for j in window.jobs.jobs if j.kind == "preview"]


def test_a_broken_param_value_is_reported_while_previewing(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    previewed(window, qtbot)
    window.steps[0].params["repeats"] = 10_000  # out of the declared 1..500 range
    window.request_preview()
    assert (
        window.status_label.property("kind") == "error"
        and "between 1 and 500" in window.status_label.text()
    )


# ------------------------------------------------------------------------- randomizers


def test_the_dice_roll_a_recipe_and_change_the_seed(
    window: MainWindow, clip_a: Path, clip_b: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    window.open_file(clip_b)
    qtbot.waitUntil(lambda: window.plain_video is not None, timeout=LONG)
    load(window, qtbot, clip_a)
    window.partner_box.setCurrentIndex(window.partner_box.findData(str(clip_b.resolve())))
    first_seed = window.seed
    window.run_randomizer("dice")
    qtbot.waitUntil(lambda: bool(window.steps), timeout=LONG)
    assert 1 <= len(window.steps) <= 3 and window.seed != first_seed
    assert window.step_list.count() == len(window.steps) and window.status_label.text().startswith(
        "Rolled"
    )
    for key in ("markov", "logistic", "predator_prey"):
        window.steps = []
        window.run_randomizer(key)
        qtbot.waitUntil(lambda: bool(window.steps), timeout=LONG)


def test_apply_recipe_replaces_everything_and_loads_the_clip(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    from moshpit_menagerie.core import pipeline
    from moshpit_menagerie.core.recipe import Step

    recipe = pipeline.make_recipe(clip_a, [Step("bloom", {"repeats": 12}), Step("stutter", {})], 77,
                                  codec="hevc", quality=17)  # fmt: skip
    window.apply_recipe(recipe)
    qtbot.waitUntil(lambda: window.plain_video is not None, timeout=LONG)
    assert window.source == clip_a.resolve() and [s.mode for s in window.steps] == [
        "bloom",
        "stutter",
    ]
    assert (window.seed, window.codec, window.quality) == (77, "hevc", 17)
    assert window.seed_box.value() == 77 and window.output.codec() == "hevc"
    previewed(window, qtbot)
    assert len(window.timeline.types) == 112


# ---------------------------------------------------------------------- keyboard


def test_shortcuts_are_registered_as_specified(window: MainWindow) -> None:
    shortcuts = {
        a.text().replace("&", ""): a.shortcut().toString() for a in window.actions() if a.shortcut()
    }
    expected = {"Open video...": "Ctrl+O", "Play / pause": "Space", "Step back one frame": "Left",
                "Step forward one frame": "Right", "Export": "R", "Roll the dice": "D",
                "Mutate...": "M", "Toggle A / B": "B"}  # fmt: skip
    for name, keys in expected.items():
        assert shortcuts[name] == keys, name


def test_keyboard_drives_playback_rendering_dice_and_mutate(
    window: MainWindow, clip_a: Path, qtbot, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    video = window.player.video
    qtbot.keyClick(window, Qt.Key.Key_Space)
    assert video.is_playing()
    qtbot.keyClick(window, Qt.Key.Key_Space)
    assert not video.is_playing()
    qtbot.keyClick(window, Qt.Key.Key_Right)
    qtbot.keyClick(window, Qt.Key.Key_Right)
    qtbot.keyClick(window, Qt.Key.Key_Left)
    assert video.position() == pytest.approx(1 / 25, abs=1e-6)
    qtbot.keyClick(window, Qt.Key.Key_D)  # roll the dice
    qtbot.waitUntil(lambda: bool(window.steps), timeout=LONG)
    assert all(get_mode(s.mode).category == "classic" for s in window.steps)  # no ffglitch here
    previewed(window, qtbot)
    qtbot.keyClick(window, Qt.Key.Key_B)
    assert window.player.current == "A"
    qtbot.keyClick(window, Qt.Key.Key_M)
    assert window.mutate_view is not None and window.mutate_view.isVisible()
    window.mutate_view.close()
    picked: list[Path] = []
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(clip_a)], ""))
    monkeypatch.setattr(window, "open_file", picked.append)
    qtbot.keyClick(window, Qt.Key.Key_O, Qt.KeyboardModifier.ControlModifier)
    assert picked == [clip_a]


def test_typing_in_a_field_does_not_trigger_shortcuts(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    edit = window.form._fields["regions"]
    edit.setFocus()  # type: ignore[attr-defined]
    qtbot.waitUntil(edit.hasFocus, timeout=2000)  # type: ignore[attr-defined]
    steps_before, playing = list(window.steps), window.player.video.is_playing()
    for key in (Qt.Key.Key_D, Qt.Key.Key_R, Qt.Key.Key_M, Qt.Key.Key_Space):
        qtbot.keyClick(edit, key)  # type: ignore[arg-type]
    assert edit.text() == "drm "  # type: ignore[attr-defined]  # typed, not executed
    assert window.steps == steps_before and window.player.video.is_playing() == playing
    assert window.mutate_view is None


# ---------------------------------------------------------------- render + CLI parity


def decoded_md5(video: Path) -> str:
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-f", "framemd5", "-"],
                         capture_output=True, text=True, check=True).stdout  # fmt: skip
    return "\n".join(
        line.rsplit(",", 1)[-1] for line in out.splitlines() if not line.startswith("#")
    )


def test_render_full_writes_the_video_and_recipe_next_to_the_clip(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    window.step_list.setCurrentRow(0)
    window.seed_box.setValue(5)
    statuses: list[str] = []
    original = window.set_status
    window.set_status = lambda text, kind="info": (statuses.append(text), original(text, kind))[1]  # type: ignore[method-assign]
    qtbot.keyClick(window, Qt.Key.Key_R)
    job = window.jobs.jobs[-1]
    assert job.kind == "render" and job.output_dir == clip_a.parent / "moshpit-out"
    qtbot.waitUntil(lambda: job.state.finished, timeout=LONG)
    assert job.state is JobState.DONE
    out = clip_a.parent / "moshpit-out" / "a-bloom-s5.mp4"
    assert out.is_file() and out.with_name("a-bloom-s5.recipe.toml").is_file()
    assert Recipe.load(out.with_name("a-bloom-s5.recipe.toml")).seed == 5
    # the callback runs on the GUI thread a moment after the worker flips the state; and the
    # status line shows the latest activity (a debounced preview may follow), so check history
    qtbot.waitUntil(lambda: f"Rendered {out}" in statuses, timeout=5000)
    assert window.default_output().name == "a-bloom-s5-2.mp4"  # never overwrites


def test_copy_as_cli_reproduces_the_gui_render(
    window: MainWindow, clip_a: Path, qtbot, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    window.form._fields["repeats"].spin.setValue(17)  # type: ignore[attr-defined]
    window.form._fields["regions"].setText("1:3")  # type: ignore[attr-defined]
    window.form._fields["regions"].editingFinished.emit()  # type: ignore[attr-defined]
    window.seed_box.setValue(9)
    window.copy_cli()
    command = QGuiApplication.clipboard().text()
    assert command == window.last_cli and command.startswith("moshpit-menagerie run bloom ")
    assert "--seed 9" in command and "--region 1:3" in command and "-p repeats=17" in command
    assert "frame_index" not in command  # parameters at their defaults are left out
    qtbot.keyClick(window, Qt.Key.Key_R)
    job = window.jobs.jobs[-1]
    qtbot.waitUntil(lambda: job.state.finished, timeout=LONG)
    gui_out = next((clip_a.parent / "moshpit-out").glob("a-bloom-s9*.mp4"))
    argv = shlex.split(command)[1:]
    cli_out = tmp_path / "cli.mp4"
    argv[argv.index("-o") + 1] = str(cli_out)
    result = CliRunner().invoke(cli_app, argv)
    assert result.exit_code == 0, result.stdout
    assert decoded_md5(cli_out) == decoded_md5(gui_out)  # the GUI teaches the CLI faithfully


def test_copy_as_cli_for_several_steps_uses_the_recipe_file(
    window: MainWindow, clip_a: Path, qtbot, tmp_path: Path
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    window.add_step("stutter")
    window.copy_cli()
    command = QGuiApplication.clipboard().text()
    assert " recipe run " in command
    recipe_path = Path(shlex.split(command)[3])
    assert recipe_path.is_file() and [s.mode for s in Recipe.load(recipe_path).steps] == [
        "bloom",
        "stutter",
    ]
    argv = shlex.split(command)[1:]
    argv[argv.index("-o") + 1] = str(tmp_path / "multi.mp4")
    assert CliRunner().invoke(cli_app, argv).exit_code == 0 and (tmp_path / "multi.mp4").is_file()


def test_save_and_load_recipe_roundtrip(
    window: MainWindow, clip_a: Path, qtbot, tmp_path: Path, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    window.add_step("pulse")
    window.form._fields["bpm"].spin.setValue(133.0)  # type: ignore[attr-defined]
    window.seed_box.setValue(31)
    target = tmp_path / "mine.toml"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    window.save_recipe_dialog()
    qtbot.waitUntil(target.is_file, timeout=LONG)
    saved = Recipe.load(target)
    assert (
        saved.seed == 31
        and [s.mode for s in saved.steps] == ["bloom", "pulse"]
        and saved.steps[1].params["bpm"] == 133.0
    )
    assert len(saved.inputs[0].sha256) == 64  # a full hash, not the preview fingerprint
    window.steps, window.seed = [], 0
    window._refresh_steps(None)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(target), ""))
    window.load_recipe_dialog()
    assert [s.mode for s in window.steps] == ["bloom", "pulse"] and window.seed == 31
    assert window.status_label.text() == f"Loaded mine.toml ({2} steps)."
    bad = tmp_path / "bad.toml"
    bad.write_text("this is not a recipe")
    window.load_recipe(bad)
    assert (
        window.status_label.property("kind") == "error"
        and "Could not open bad.toml" in window.status_label.text()
    )


# ------------------------------------------------------------ appearance and settings


def test_toolbar_has_the_main_actions_and_can_be_hidden(window: MainWindow) -> None:
    names = [a.text().replace("&", "") for a in window.toolbar.actions() if not a.isSeparator()]
    assert names == [
        "Open video...",
        "Open recipe...",
        "Save recipe...",
        "Roll the dice",
        "Mutate...",
        "Settings...",
    ]
    assert all(not a.icon().isNull() for a in window.toolbar.actions() if not a.isSeparator())
    assert "(Ctrl+O)" in window.open_action.toolTip() and "(D)" in window.dice_action.toolTip()
    toggle = window.toolbar.toggleViewAction()
    toggle.trigger()
    assert window.toolbar.isHidden()
    toggle.trigger()
    assert not window.toolbar.isHidden()


def test_theme_menu_reduce_motion_and_settings_window(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]

    actions = {a.text().replace("&", ""): a for a in window.actions()}
    assert "Calm theme" not in actions  # a single theme needs no menu entry
    actions["Reduce motion"].trigger()
    assert window.prefs.reduce_motion and cfg.load_config().reduce_motion == "true"
    assert not window.settings.isVisible()
    actions["Settings..."].trigger()
    assert window.settings.isVisible()
    window.settings.reduce.setChecked(False)
    assert not window.prefs.reduce_motion and not window.motion_action.isChecked()


def test_closing_the_window_cancels_running_jobs(qtbot) -> None:  # type: ignore[no-untyped-def]
    import threading

    cfg.set_value("gpu_backend", "cpu")
    w = MainWindow(Prefs())
    qtbot.addWidget(w)
    started = threading.Event()

    def forever(ctx) -> None:  # type: ignore[no-untyped-def]
        started.set()
        while not ctx.cancel.is_set():
            ctx.cancel.wait(0.01)

    job = w.jobs.submit("forever", forever)
    qtbot.waitUntil(started.is_set, timeout=5000)
    w.close()
    assert job.state is JobState.CANCELLED


def test_main_picks_xcb_on_wayland_and_opens_files(
    monkeypatch: pytest.MonkeyPatch, clip_a: Path
) -> None:
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    created: list[object] = []
    monkeypatch.setattr(QApplication, "exec", lambda self=None: (created.append("ran"), 0)[1])
    monkeypatch.setattr(MainWindow, "open_file", lambda self, p: created.append(p))
    monkeypatch.setattr(MainWindow, "show", lambda self: None)
    import os

    code = gui_app.main(["prog", str(clip_a), "missing.mp4"])
    assert os.environ["QT_QPA_PLATFORM"] == "xcb" and code == 0
    assert created == [clip_a, "ran"]


def test_launcher_explains_what_to_install_when_pyside_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    from moshpit_menagerie.gui import launcher

    monkeypatch.setitem(sys.modules, "moshpit_menagerie.gui.app", None)  # makes the import fail
    with pytest.raises(SystemExit) as info:
        launcher.main()
    message = str(info.value)
    assert (
        "PySide6" in message and "moshpit-menagerie[gui]" in message and "pacman -S mpv" in message
    )


def test_partner_clip_is_prepared_and_can_be_shown(
    window: MainWindow, clip_a: Path, clip_b: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.media.add_file(clip_b)
    assert window.player.partner is None and not window.player.partner_btn.isEnabled()
    window.partner_box.setCurrentIndex(window.partner_box.findData(str(clip_b.resolve())))
    window.add_step("cross_mosh")  # needs a second clip: the Partner clip box supplies it
    assert window.steps[0].params["clip_b"] == str(clip_b.resolve())
    qtbot.waitUntil(lambda: window.player.partner is not None, timeout=LONG)
    assert window.player.partner_btn.isEnabled()
    window.player.toggle_partner()
    assert window.player.view() == "P" and window.player.partner_btn.isChecked()
    window.partner_box.setCurrentIndex(0)  # the step still names its own partner
    assert window.effective_partner() == clip_b.resolve()
    window.remove_step()
    qtbot.waitUntil(lambda: window.player.partner is None, timeout=LONG)
    assert window.player.view() != "P"


# ------------------------------------------------------------- recipe panel (phase C)


def test_step_rows_show_names_summaries_and_regions(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    from moshpit_menagerie.gui.step_list import NAME_ROLE, REGIONS_ROLE, SUMMARY_ROLE

    load(window, qtbot, clip_a)
    window.add_step("hold_and_bleed")
    item = window.step_list.item(0)
    assert (
        item.data(NAME_ROLE) == "Hold and bleed" and item.data(SUMMARY_ROLE) == "default settings"
    )
    window.form._fields["burst_len"].spin.setValue(7)  # type: ignore[attr-defined]
    window.on_timeline_regions([(0.5, 1.5), (2.0, 3.0)])
    item = window.step_list.item(0)
    assert "burst len 7" in item.data(SUMMARY_ROLE) and item.data(REGIONS_ROLE) == 2


def test_duplicate_reorder_delete_and_context_actions(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    for mode in ("bloom", "stutter", "pulse"):
        window.add_step(mode)
    window.step_list.setCurrentRow(0)
    window.form._fields["repeats"].spin.setValue(9)  # type: ignore[attr-defined]
    window.duplicate_step()
    assert [s.mode for s in window.steps] == ["bloom", "bloom", "stutter", "pulse"]
    assert (
        window.steps[1].params == window.steps[0].params and window.steps[1] is not window.steps[0]
    )
    assert window.step_list.currentRow() == 1
    window.reorder_steps([0, 2, 1, 3])  # what a drag of "stutter" up one row reports
    assert [s.mode for s in window.steps] == ["bloom", "stutter", "bloom", "pulse"]
    window.reorder_steps([0, 0, 1])  # stale/invalid: ignored, list resynced
    assert len(window.steps) == 4 and window.step_list.count() == 4
    window.step_list.setCurrentRow(3)
    QTest.keyClick(window.step_list, Qt.Key.Key_Delete)  # Delete removes the selected step
    assert [s.mode for s in window.steps] == ["bloom", "stutter", "bloom"]
    window.step_list.resetRequested.emit()  # "Reset parameters" from the context menu
    assert not window.up_button.isEnabled() or window.step_list.currentRow() > 0


def test_a_real_drag_reorders_the_steps(window: MainWindow, clip_a: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    for mode in ("bloom", "stutter", "pulse"):
        window.add_step(mode)
    from moshpit_menagerie.gui.step_list import ORIGINAL_ROLE

    view = window.step_list
    item = view.takeItem(2)  # drop "pulse" at the top, as an InternalMove does
    view.insertItem(0, item)
    view.model().rowsMoved.emit(view.rootIndex(), 2, 2, view.rootIndex(), 0)
    qtbot.waitUntil(lambda: [s.mode for s in window.steps][0] == "pulse", timeout=3000)
    assert [view.item(i).data(ORIGINAL_ROLE) for i in range(3)] == [0, 1, 2]  # renumbered


def test_form_reset_buttons_appear_only_for_changed_parameters(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    qtbot.wait(50)  # the form's rows are shown by a queued call
    form = window.form
    assert "Bloom parameters" in form.title.text() and form.description.text().endswith(".")
    assert not any(b.isVisibleTo(form) for b in form._resets.values())
    form._fields["repeats"].spin.setValue(12)  # type: ignore[attr-defined]
    assert form._resets["repeats"].isVisibleTo(form) and not form._resets["spacing"].isVisibleTo(
        form
    )
    form._resets["repeats"].click()
    assert form.values()["repeats"] == 30 and not form._resets["repeats"].isVisibleTo(form)
    assert window.steps[0].params["repeats"] == 30
    form._fields["spacing"].spin.setValue(4)  # type: ignore[attr-defined]
    form.reset_button.click()  # "Reset all" in the header
    assert form.values()["spacing"] == 1


def test_units_are_shown_only_when_the_doc_gives_one(window: MainWindow) -> None:
    from moshpit_menagerie.gui.param_form import unit_suffix
    from moshpit_menagerie.modes.base import get_mode, param_specs

    specs = {s.name: s for s in param_specs(get_mode("pulse").Params)}
    assert unit_suffix(specs["bpm"]) == " BPM"
    assert unit_suffix(specs["depth"]) in ("", " frames")


def test_output_section_codec_labels_quality_and_output_file(
    window: MainWindow, clip_a: Path, qtbot, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    out = window.output
    assert out.codec_box.itemText(0) == "H.264 (MP4)" and out.codec_box.itemData(0) == "h264"
    out.codec_box.setCurrentIndex(out.codec_box.findData("ffv1"))
    assert window.codec == "ffv1"
    quality = window.quality_box
    quality.slider.setValue(quality.slider.maximum())  # far right = better = lowest CQ
    assert window.quality == 0
    captions = [label.text() for label in quality.findChildren(type(quality.value_label))]
    assert "smaller file" in captions and "better quality" in captions
    quality.setValue(30)
    assert window.quality == 30 and quality.slider.value() == 21
    out.set_expanded(False)
    assert out.body.isHidden()
    out.set_expanded(True)
    load(window, qtbot, clip_a)
    assert window.output.output_edit.text().endswith(".mkv")  # ffv1 -> mkv
    assert window.output_name.text().startswith("→ ") and window.output_name.text().endswith(".mkv")
    chosen = tmp_path / "mine.mp4"
    window.output_override = chosen
    window._refresh_output()
    assert window.default_output() == chosen and window.output_name.text() == "→ mine.mp4"
    assert str(chosen) in window.output.output_edit.text()


def test_overflow_menu_lists_recipe_actions(window: MainWindow) -> None:
    menu = window.overflow.menu()
    assert menu is not None
    names = [a.text().replace("&", "") for a in menu.actions()]
    assert names == ["Copy as CLI command", "Open recipe...", "Save recipe..."]


def test_removing_the_partner_from_the_bin_resets_the_partner_box(
    window: MainWindow, clip_a: Path, clip_b: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.media.add_file(clip_b)
    window.use_as_partner(clip_b.resolve())  # the bin's context-menu action
    assert window.partner_box.currentData() == str(clip_b.resolve())
    assert window.media.role_of(clip_b.resolve()) == "PARTNER"
    assert window.media.role_of(clip_a.resolve()) == "SOURCE"
    window.media.remove_file(clip_b.resolve())
    assert window.partner_box.currentData() == ""
    assert [window.partner_box.itemText(i) for i in range(window.partner_box.count())] == [
        "(none)",
        clip_a.name,
    ]
    assert window.effective_partner() is None


def test_empty_state_open_button_and_preparing_message(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    assert window.player.stack.currentIndex() == 0
    window.open_file(clip_a)
    assert "Preparing" in window.player.empty.title.text()
    qtbot.waitUntil(lambda: window.plain_video is not None, timeout=LONG)
    assert window.player.stack.currentIndex() == 1


def test_removing_the_loaded_clip_empties_the_player_and_timeline(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    previewed(window, qtbot)
    assert window.player.stack.currentIndex() == 1 and len(window.timeline.types) == 130
    window.media.remove_file(clip_a.resolve())
    assert window.source is None and window.plain_video is None and window.preview_result is None
    assert window.player.stack.currentIndex() == 0 and not window.player.original_btn.isEnabled()
    assert window.player.a is None and window.player.b is None
    assert len(window.timeline.types) == 0 and window.timeline.duration == 0
    assert window.output_name.text() == "" and not window._debounce.isActive()
    assert [s.mode for s in window.steps] == ["bloom"]  # the recipe is kept
    window.render_full()  # no clip: a message, not a crash
    assert window.status_label.property("kind") == "error"
    load(window, qtbot, clip_a)  # the same clip can come back
    assert window.player.stack.currentIndex() == 1


# --------------------------------------------------- phase E: docks, status bar, log


def test_jobs_and_log_are_tabs_under_the_media_bin_with_view_toggles(
    window: MainWindow,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    tabs = window.bottom_tabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["Jobs", "Log"]
    assert window.left_split.widget(1) is tabs  # below the bin, inside the left panel
    view = next(a.menu() for a in window.menuBar().actions() if a.text() == "&View")
    texts = [a.text() for a in view.actions()]
    assert "Jobs" in texts and "Log" in texts
    window.log_tab_action.trigger()  # View > Log raises that tab
    assert tabs.currentWidget() is window.log_panel
    window.jobs_tab_action.trigger()
    assert tabs.currentWidget() is window.jobs_panel


def test_log_panel_shows_runner_commands_and_is_capped(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    import logging

    from moshpit_menagerie.gui.log_panel import MAX_LINES

    logging.getLogger("moshpit_menagerie.core.runner").info("run: ffmpeg -i in.mp4 out.mp4")
    qtbot.waitUntil(
        lambda: "run: ffmpeg -i in.mp4 out.mp4" in window.log_panel.toPlainText(), timeout=3000
    )
    for i in range(MAX_LINES + 50):
        logging.getLogger("moshpit_menagerie.test").info("line %d", i)
    qtbot.waitUntil(
        lambda: f"line {MAX_LINES + 49}" in window.log_panel.toPlainText(), timeout=5000
    )
    assert window.log_panel.blockCount() <= MAX_LINES
    window.log_panel.detach()
    logging.getLogger("moshpit_menagerie.test").info("after detach")
    qtbot.wait(50)
    assert "after detach" not in window.log_panel.toPlainText()


def test_info_messages_revert_to_ready_but_errors_stay(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window._status_timer.setInterval(40)
    window.set_status("Something happened.", "info")
    assert window.status_label.text() == "Something happened."
    qtbot.waitUntil(lambda: window.status_label.text() == "Ready.", timeout=3000)
    window.set_status("It broke.", "error")
    qtbot.wait(150)
    assert (
        window.status_label.text() == "It broke."
        and window.status_label.property("kind") == "error"
    )
    window.set_status("Done.", "ok")
    qtbot.wait(150)
    assert window.status_label.text() == "Done."


def test_status_bar_indicators(window: MainWindow, qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from moshpit_menagerie.core.hw import GpuDevice, HwProfile
    from moshpit_menagerie.gui.status_widgets import gpu_label

    assert gpu_label(HwProfile(backend="cpu")) == "CPU"
    cuda = HwProfile(
        backend="cuda", devices=(GpuDevice("nvidia", "0", "NVIDIA GeForce RTX 4070 Laptop GPU"),)
    )
    assert gpu_label(cuda) == "CUDA · RTX 4070 Laptop GPU"
    assert gpu_label(HwProfile(backend="vaapi")) == "VAAPI"
    qtbot.waitUntil(lambda: window.gpu_indicator.text() != "GPU: checking...", timeout=20000)
    assert window.gpu_indicator.text().startswith("GPU: ")  # cfg gpu_backend=cpu in this fixture
    assert window.gpu_indicator.text() == "GPU: CPU"
    assert window.tool_indicator.text() in ("ffglitch found", "ffglitch missing")
    window.tool_indicator.click()
    assert window.settings.isVisible()  # clicking the indicator opens Settings
    ind = window.jobs_indicator
    ind.set_state(0, None, reduce_motion=False)
    assert ind.label.text() == "No jobs running" and ind.bar.isHidden()
    ind.set_state(2, None, reduce_motion=False)
    assert (
        ind.label.text() == "2 jobs running" and not ind.bar.isHidden() and ind.bar.maximum() == 0
    )
    ind.set_state(1, 40, reduce_motion=True)
    assert ind.label.text() == "1 job running" and (ind.bar.maximum(), ind.bar.value()) == (100, 40)


def test_hidden_background_jobs_do_not_count_as_work_at_exit(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    qtbot.waitUntil(lambda: not window.jobs.active(), timeout=20000)
    assert window.work_done() == ()  # the GPU detection job is not "work"


# ------------------------------------------------ partner clip box and plain-word labels


def test_box_lights_up_while_a_step_needs_a_partner(
    window: MainWindow,
    clip_a: Path,
    clip_b: Path,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    load(window, qtbot, clip_a)
    window.media.add_file(clip_b)
    picker = window.partner_picker
    assert picker.property("needed") is False and picker.hint.isHidden()
    window.add_step("bloom")  # needs nothing
    assert picker.property("needed") is False
    window.add_step("cross_mosh")  # needs clip_b and there is no partner yet
    assert picker.property("needed") is True and not picker.hint.isHidden()
    assert "Cross mosh" in picker.hint.text()
    window.partner_box.setCurrentIndex(window.partner_box.findData(str(clip_b.resolve())))
    assert picker.property("needed") is False and picker.hint.isHidden()


def test_choosing_a_partner_fills_every_step_that_needs_one(
    window: MainWindow,
    clip_a: Path,
    clip_b: Path,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    load(window, qtbot, clip_a)
    window.media.add_file(clip_b)
    window.add_step("cross_mosh")
    window.add_step("bloom")
    window.add_step("splice_swap")
    window.step_list.setCurrentRow(1)  # the selected step needs nothing: all are still filled
    window.partner_box.setCurrentIndex(window.partner_box.findData(str(clip_b.resolve())))
    filled = {s.mode: s.params.get("clip_b") for s in window.steps if "clip_b" in s.params}
    assert filled and all(v == str(clip_b.resolve()) for v in filled.values())
    assert window.steps_missing_partner() == []


def test_preview_and_export_wait_for_the_partner(
    window: MainWindow,
    clip_a: Path,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    load(window, qtbot, clip_a)
    window.add_step("cross_mosh")
    window.request_preview()
    assert "Preview paused" in window.status_label.text() and not window.jobs.active("preview")
    window.render_full()
    assert "Cannot export" in window.status_label.text()
    assert not window.jobs.active("render")


def test_dropping_a_video_on_the_box_makes_it_the_partner(
    window: MainWindow,
    clip_a: Path,
    clip_b: Path,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    load(window, qtbot, clip_a)
    window.add_step("cross_mosh")
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(clip_b))])
    drop = QDropEvent(
        QPointF(5, 5), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )  # fmt: skip
    window.partner_picker.dropEvent(drop)
    assert window.partner_picker.acceptDrops() and drop.isAccepted()
    assert window.partner_box.currentData() == str(clip_b.resolve())
    assert window.steps[0].params["clip_b"] == str(clip_b.resolve())
    assert window.source == clip_a.resolve()  # the main clip is untouched


def test_transfer_modes_are_named_and_ordered_clearly(qtbot) -> None:  # type: ignore[no-untyped-def]
    assert display_name("transfer") == "Vector transfer"
    assert display_name("flow_transfer") == "Optical flow transfer"
    assert display_name("flow_warp") == "Flow warp"
    chooser = StepChooser(lambda: ("classic", "vector", "transfer"))
    qtbot.addWidget(chooser)
    chooser.populate()
    shown = [m for m in chooser.visible_modes() if m in ("transfer", "flow_transfer", "flow_warp")]
    assert shown == ["transfer", "flow_transfer", "flow_warp"]
    chooser.search.setText("vector")  # the new name is searchable
    assert "transfer" in chooser.visible_modes()


def test_buttons_use_plain_words(window: MainWindow) -> None:
    assert window.picker.add.text() == "Add mosh effect"
    assert window.render_button.text().startswith("Export")
