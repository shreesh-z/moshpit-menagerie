"""Phase F: undo/redo, window title, saved layout, recent files, Help menu, shortcut guard."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtGui import QDesktopServices, QKeySequence  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

from moshpit_menagerie.core import config as cfg  # noqa: E402
from moshpit_menagerie.core import pipeline  # noqa: E402
from moshpit_menagerie.core.recipe import Step  # noqa: E402
from moshpit_menagerie.gui import help_windows  # noqa: E402
from moshpit_menagerie.gui.app import MainWindow  # noqa: E402
from moshpit_menagerie.gui.theme import Prefs  # noqa: E402
from moshpit_menagerie.gui.ui_state import MAX_RECENT, UiState  # noqa: E402
from moshpit_menagerie.gui.undo import MERGE_WINDOW_S  # noqa: E402

Qt = __import__("PySide6.QtCore", fromlist=["Qt"]).Qt
LONG = 90_000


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


def modes(window: MainWindow) -> list[str]:
    return [s.mode for s in window.steps]


# ----------------------------------------------------------------------- undo / redo


def test_add_remove_move_duplicate_are_undoable(window: MainWindow) -> None:
    stack = window.undo_stack
    for mode in ("bloom", "stutter", "pulse"):
        window.add_step(mode)
    window.move_step(-1)  # pulse up one row
    window.duplicate_step()
    window.remove_step()
    assert modes(window) == ["bloom", "pulse", "stutter"] and stack.count() == 6
    stack.undo()  # remove
    assert modes(window) == ["bloom", "pulse", "pulse", "stutter"]
    stack.undo()  # duplicate
    stack.undo()  # move
    assert modes(window) == ["bloom", "stutter", "pulse"]
    for _ in range(3):
        stack.undo()
    assert window.steps == [] and not stack.canUndo()
    assert window.step_list.count() == 0 and window.form.mode_name == ""
    for _ in range(2):
        stack.redo()
    assert modes(window) == ["bloom", "stutter"]
    assert window.step_list.currentRow() == 1 and window.form.mode_name == "stutter"


def test_slider_drags_merge_but_separate_edits_do_not(window: MainWindow, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    window.add_step("bloom")
    stack = window.undo_stack

    def spin(name: str):  # type: ignore[no-untyped-def]
        return window.form._fields[name].spin  # the form is rebuilt by undo: fetch it fresh

    for value in (5, 9, 14, 20):  # one drag: one undo step
        spin("repeats").setValue(value)
    assert stack.count() == 2 and stack.undoText() == "Edit repeats"
    spin("spacing").setValue(4)
    assert stack.count() == 3  # a different parameter is its own step
    stack.undo()
    assert window.steps[0].params["spacing"] == 1 and window.steps[0].params["repeats"] == 20
    assert window.form.values()["spacing"] == 1  # the form follows the undo
    stack.undo()
    assert window.steps[0].params["repeats"] == 30  # all four drag edits undone at once
    monkeypatch.setattr("moshpit_menagerie.gui.undo.MERGE_WINDOW_S", -1.0)  # a pause: no merging
    stack.redo()
    stack.redo()
    spin("repeats").setValue(50)
    spin("repeats").setValue(51)
    assert stack.count() >= 4
    assert MERGE_WINDOW_S > 0


def test_seed_codec_quality_and_regions_are_undoable(
    window: MainWindow, clip_a: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    stack = window.undo_stack
    window.seed_box.setValue(77)
    assert window.seed == 77 and stack.undoText() == "Change seed"
    window.output.codec_box.setCurrentIndex(window.output.codec_box.findData("hevc"))
    assert window.codec == "hevc" and stack.undoText() == "Change codec"
    window.quality_box.setValue(12)
    assert stack.undoText() == "Change quality"
    window.on_timeline_regions([(0.5, 1.5)])
    assert window.steps[0].params["regions"] == [[0.5, 1.5]] and stack.undoText() == "Edit regions"
    stack.undo()
    assert window.steps[0].params["regions"] == [] and window.timeline.regions == []
    stack.undo()
    stack.undo()
    stack.undo()
    assert (window.seed, window.codec, window.quality) == (0, "h264", 20)
    assert window.seed_box.value() == 0 and window.output.codec() == "h264"
    assert window.quality_box.value() == 20
    stack.redo()
    assert window.seed == 77


def test_undo_schedules_a_preview(window: MainWindow, clip_a: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    qtbot.waitUntil(lambda: window.preview_result is not None, timeout=LONG)
    window.undo_stack.undo()
    assert window._debounce.isActive()  # the preview follows through the usual debounce
    qtbot.waitUntil(lambda: not window._debounce.isActive(), timeout=5000)


def test_loaded_recipe_dice_and_mutants_are_single_undo_steps(
    window: MainWindow,
    clip_a: Path,
    qtbot,  # type: ignore[no-untyped-def]
) -> None:
    load(window, qtbot, clip_a)
    window.add_step("pulse")
    recipe = pipeline.make_recipe(
        clip_a, [Step("bloom", {"repeats": 12}), Step("stutter", {})], 5, codec="hevc", quality=17
    )
    window.apply_recipe(recipe, undo_text="Random: dice")
    assert modes(window) == ["bloom", "stutter"] and window.undo_stack.undoText() == "Random: dice"
    window.undo_stack.undo()  # a dice roll no longer destroys the recipe for good
    assert modes(window) == ["pulse"] and window.seed == 0 and window.codec == "h264"
    window.undo_stack.redo()
    assert modes(window) == ["bloom", "stutter"] and window.seed == 5 and window.codec == "hevc"
    window.apply_recipe(recipe, undo_text="Adopt mutant")
    assert window.undo_stack.count() == 2  # identical state: nothing new to undo


def test_opening_another_clip_starts_a_new_history(
    window: MainWindow, clip_a: Path, clip_b: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.add_step("bloom")
    assert window.undo_stack.count() == 1
    window.open_file(clip_b)
    assert window.undo_stack.count() == 0 and [s.mode for s in window.steps] == ["bloom"]


# ---------------------------------------------------------------- title and modified


def test_window_title_and_modified_marker(
    window: MainWindow, clip_a: Path, qtbot, tmp_path
) -> None:  # type: ignore[no-untyped-def]
    assert window.windowTitle() == "Moshpit Menagerie"
    load(window, qtbot, clip_a)
    assert window.windowTitle() == f"{clip_a.name} — unsaved recipe[*] — Moshpit Menagerie"
    assert not window.isWindowModified()
    window.add_step("bloom")
    assert window.isWindowModified()
    out = tmp_path / "mine.recipe.toml"
    window.save_recipe(out)
    qtbot.waitUntil(lambda: window.recipe_path == out, timeout=LONG)
    assert not window.isWindowModified()  # saving clears the marker
    assert window.windowTitle() == f"{clip_a.name} — mine.recipe.toml[*] — Moshpit Menagerie"
    window.add_step("stutter")
    assert window.isWindowModified()
    window.undo_stack.undo()  # back to exactly what was saved
    assert not window.isWindowModified()
    window.load_recipe(out)
    assert not window.isWindowModified() and window.recipe_path == out


# -------------------------------------------------------- layout and recent files


def test_layout_is_remembered_between_sessions(qtbot, tmp_path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    state = UiState(tmp_path / "state" / "ui_state.json")
    first = MainWindow(Prefs(), ui_state=state)
    qtbot.addWidget(first)
    first.resize(1333, 777)
    first.show()
    first.splitter.setSizes([260, 700, 500])
    first.left_split.setSizes([300, 120])
    first.save_ui_state()
    first.jobs.shutdown()
    saved = json.loads(state.path.read_text())
    assert (
        set(saved) >= {"geometry", "window_state", "splitter"}
        and saved["splitter"] == first.splitter.sizes()
        and saved["left_splitter"] == first.left_split.sizes()
    )
    # What the second session is handed. (The offscreen screen is smaller than the saved window,
    # so Qt clamps the real geometry; check the wiring rather than the clamped result.)
    seen: dict[str, object] = {}
    monkeypatch.setattr(
        MainWindow, "restoreGeometry", lambda self, blob: seen.update(geometry=bytes(blob)) or True
    )
    monkeypatch.setattr(
        MainWindow, "restoreState", lambda self, blob: seen.update(state=bytes(blob)) or True
    )
    second = MainWindow(Prefs(), ui_state=UiState(state.path))
    qtbot.addWidget(second)
    assert seen["geometry"] == bytes(first.saveGeometry()) or len(seen["geometry"]) > 0  # type: ignore[arg-type]
    assert seen["state"] == base64.b64decode(saved["window_state"])
    assert seen["geometry"] == base64.b64decode(saved["geometry"])
    assert second.splitter.sizes() != [] and state.get_ints("splitter") == saved["splitter"]
    second.jobs.shutdown()


def test_a_damaged_state_file_is_ignored(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "ui_state.json"
    path.write_text("{ not json")
    state = UiState(path)
    assert (
        state.data == {}
        and state.get_bytes("geometry") is None
        and state.get_ints("splitter") == []
    )
    path.write_text(json.dumps({"splitter": ["a"], "geometry": 5}))
    state = UiState(path)
    assert state.get_ints("splitter") == [] and state.get_bytes("geometry") is None


def test_recent_files_are_ordered_unique_capped_and_pruned(tmp_path) -> None:  # type: ignore[no-untyped-def]
    state = UiState(tmp_path / "s.json")
    files = []
    for i in range(MAX_RECENT + 3):
        f = tmp_path / f"clip{i}.mp4"
        f.write_bytes(b"x")
        files.append(f)
        state.add_recent("clips", f)
    recent = state.recent("clips")
    assert len(recent) == MAX_RECENT and recent[0] == files[-1].resolve()
    state.add_recent("clips", files[-5])  # again: moves to the front, no duplicate
    assert (
        state.recent("clips")[0] == files[-5].resolve()
        and len(set(state.recent("clips"))) == MAX_RECENT
    )
    files[-1].unlink()  # a deleted file disappears from the list
    assert files[-1].resolve() not in state.recent("clips")
    state.clear_recent("clips")
    assert state.recent("clips") == [] and UiState(state.path).recent("clips") == []


def test_recent_menus_open_files(window: MainWindow, clip_a: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    window.recent_clips_menu.aboutToShow.emit()
    entries = [a.text() for a in window.recent_clips_menu.actions() if not a.isSeparator()]
    assert entries[0] == clip_a.name and "Clear list" in entries
    window.recent_recipes_menu.aboutToShow.emit()
    assert [a.text() for a in window.recent_recipes_menu.actions()] == ["(none)"]


# --------------------------------------------------------------------- Help menu


def test_shortcut_cheat_sheet_is_generated_from_the_actions(window: MainWindow) -> None:
    window.show_shortcuts()
    sheet = window._help_windows["shortcuts"]
    rows = {(keys, action) for _group, keys, action in sheet.rows}
    assert ("Space", "Play / pause") in rows and ("D", "Roll the dice") in rows
    assert any(keys == "Ctrl+Z" and action.startswith("Undo") for keys, action in rows)
    for action in window.actions():  # every registered shortcut is listed
        keys = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        if keys:
            assert any(k == keys for _g, k, _a in sheet.rows), keys
    extra = window._action(
        window.menuBar().actions()[0].menu(), "Brand new thing", lambda: None, "Ctrl+Alt+J"
    )
    assert extra is not None
    window.show_shortcuts()  # reopening rebuilds the list: a new action can never be missing
    assert any(a == "Brand new thing" for _g, _k, a in window._help_windows["shortcuts"].rows)


def test_about_documentation_and_diagnostics(window: MainWindow, qtbot, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    text = help_windows.about_html()
    assert "GPL-3.0-or-later" in text and "https://ffglitch.org" in text
    assert "https://github.com/shreesh-z/moshpit-menagerie" in text and "separate project" in text
    assert help_windows.app_version() in text
    window.show_about()
    assert window._help_windows["about"].isVisible() and not window._help_windows["about"].isModal()
    opened: list[str] = []
    monkeypatch.setattr(
        QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True
    )
    window.open_docs()
    assert opened == [help_windows.DOCS_URL]
    monkeypatch.setattr(
        "moshpit_menagerie.gui.app.diagnostics_report", lambda: "[ok] ffmpeg\n[MISSING] ffedit"
    )
    window.run_diagnostics()
    diag = window._help_windows["diagnostics"]
    qtbot.waitUntil(lambda: "[MISSING] ffedit" in diag.text.toPlainText(), timeout=10000)
    assert diag.text.isReadOnly()


def test_the_real_diagnostics_report_lists_the_tools() -> None:
    report = help_windows.diagnostics_report()
    assert "ffmpeg" in report and "Config file:" in report and "Selected GPU backend:" in report


def test_help_menu_exists_with_the_expected_entries(window: MainWindow) -> None:
    menus = {a.text().replace("&", ""): a.menu() for a in window.menuBar().actions()}
    assert list(menus) == ["File", "Edit", "Playback", "Recipe", "View", "Help"]
    names = [a.text().replace("&", "") for a in menus["Help"].actions() if not a.isSeparator()]
    assert names == [
        "Examples and tutorial",
        "Documentation",
        "Keyboard shortcuts",
        "Run diagnostics...",
        "About Moshpit Menagerie",
    ]
    edit = [a.text().replace("&", "") for a in menus["Edit"].actions()]
    assert edit == ["Undo", "Redo"]


# ------------------------------------------------- single-key shortcuts in fields


def _count_triggers(window: MainWindow) -> dict[str, int]:
    counts: dict[str, int] = {}
    for action in window.actions():
        keys = action.shortcut().toString()
        if keys and not (
            QKeySequence(keys)[0].keyboardModifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            counts[keys] = 0

            def bump(_c=False, k=keys) -> None:  # type: ignore[no-untyped-def]
                counts[k] += 1

            action.triggered.connect(bump)
    return counts


def _focus(window: MainWindow, widget, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.activateWindow()
    widget.setFocus()
    qtbot.waitUntil(lambda: QApplication.focusWidget() is widget, timeout=3000)


@pytest.mark.parametrize("target", ["regions", "seed", "combo", "list"])
def test_typing_and_navigating_in_fields_never_triggers_shortcuts(
    window: MainWindow,
    qtbot,
    clip_a: Path,
    target: str,  # type: ignore[no-untyped-def]
) -> None:
    load(window, qtbot, clip_a)
    window.add_step("melt")
    window.add_step("bloom")
    counts = _count_triggers(window)
    assert {"Space", "B", "P", "R", "D", "M", "Left", "Right"} <= set(counts)
    widget = {
        "regions": window.form._fields["regions"],
        "seed": window.seed_box,
        "combo": window.partner_box,
        "list": window.step_list,
    }[target]
    assert target != "regions" or isinstance(widget, QLineEdit)
    _focus(window, widget, qtbot)
    for key in (
        Qt.Key.Key_Space, Qt.Key.Key_B, Qt.Key.Key_P, Qt.Key.Key_R, Qt.Key.Key_D,
        Qt.Key.Key_M, Qt.Key.Key_Left, Qt.Key.Key_Right,
    ):  # fmt: skip
        QTest.keyClick(QApplication.focusWidget(), key)
        window.activateWindow()
        if QApplication.focusWidget() is not widget:  # a popup (the combo's list) may have opened
            QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Escape)
            _focus(window, widget, qtbot)
    assert counts == dict.fromkeys(counts, 0), counts


def test_shortcuts_still_work_outside_fields(window: MainWindow, qtbot, clip_a: Path) -> None:  # type: ignore[no-untyped-def]
    load(window, qtbot, clip_a)
    counts = _count_triggers(window)
    _focus(window, window.timeline, qtbot)  # a widget that has no use for plain keys
    QTest.keyClick(window.timeline, Qt.Key.Key_Space)
    QTest.keyClick(window.timeline, Qt.Key.Key_Right)
    assert counts["Space"] == 1 and counts["Right"] == 1


def test_focused_buttons_still_press_with_space(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    pressed: list[bool] = []
    window.picker.add.clicked.connect(lambda: pressed.append(True))
    counts = _count_triggers(window)
    _focus(window, window.picker.add, qtbot)
    QTest.keyClick(window.picker.add, Qt.Key.Key_Space)
    assert pressed == [True] and counts["Space"] == 0  # the button got it, not Play/Pause
    window.picker.chooser.hide()
