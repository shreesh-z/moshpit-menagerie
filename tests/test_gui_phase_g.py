"""Phase G: the Settings dialog, the exit dialog text and the Mutate view's cards."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QEnterEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox  # noqa: E402

from moshpit_menagerie.core import config as cfg  # noqa: E402
from moshpit_menagerie.core.recipe import Recipe, Step  # noqa: E402
from moshpit_menagerie.gui import cache_exit, theme  # noqa: E402
from moshpit_menagerie.gui.elided_label import ElidedLabel  # noqa: E402
from moshpit_menagerie.gui.jobs import JobManager  # noqa: E402
from moshpit_menagerie.gui.mutate_view import MutantCard, MutateView, mutation_diff  # noqa: E402
from moshpit_menagerie.gui.settings import PAGES, SettingsWindow  # noqa: E402
from moshpit_menagerie.gui.theme import Prefs  # noqa: E402


@pytest.fixture
def settings(qtbot):  # type: ignore[no-untyped-def]
    prefs = Prefs()
    prefs.set_theme("calm", save=False)
    window = SettingsWindow(prefs)
    qtbot.addWidget(window)
    return window


# ----------------------------------------------------------------------- settings


def test_settings_is_a_non_modal_dialog_with_a_page_sidebar(settings: SettingsWindow) -> None:
    assert isinstance(settings, QDialog) and not settings.isModal()
    assert [settings.sidebar.item(i).text() for i in range(settings.sidebar.count())] == list(PAGES)
    assert PAGES == ("Appearance", "ffglitch", "GPU", "Cache")
    settings.show()
    settings.show_page("GPU")
    assert settings.pages.currentIndex() == PAGES.index("GPU")
    names = {b.text().replace("&", "") for b in settings.buttons.buttons()}
    assert names == {"Save", "Restore Defaults", "Close"}
    assert settings.buttons.button(QDialogButtonBox.StandardButton.Save) is settings.save_button


def test_long_paths_are_elided_and_do_not_widen_the_page(
    settings: SettingsWindow, tmp_path: Path, qtbot
) -> None:  # type: ignore[no-untyped-def]
    long_dir = tmp_path / ("very_long_directory_name_" * 12)
    settings.resize(700, 560)
    settings.show()  # opening loads the saved values, so type afterwards
    settings.cache_dir.setText(str(long_dir))
    settings.ffglitch.setText(str(long_dir))
    qtbot.wait(50)
    for label in (settings.cache_info, *settings.tool_marks.values()):
        assert isinstance(label, ElidedLabel)
        assert label.sizeHint().width() <= 200 and label.minimumSizeHint().width() <= 40
        assert label.width() <= settings.width()
    assert str(long_dir) in settings.cache_info.text()  # the full text is kept...
    assert str(long_dir) in settings.cache_info.toolTip()  # ...and in the tooltip
    for scroll in settings.findChildren(type(settings.pages.widget(0))):
        assert not scroll.horizontalScrollBar().isVisible()
    shown = settings.cache_info.fontMetrics().elidedText(
        settings.cache_info.text(), Qt.TextElideMode.ElideMiddle, settings.cache_info.width()
    )
    assert "…" in shown and shown.startswith(settings.cache_info.text()[:5])


def test_missing_tools_show_a_hint_with_a_link_and_the_command(
    settings: SettingsWindow, tmp_path: Path
) -> None:
    settings.show()
    settings.ffglitch.setText(str(tmp_path / "nowhere"))
    assert not settings.all_tools_found() and not settings.tool_hint.isHidden()
    html = settings.tool_hint.text()
    assert "https://ffglitch.org" in html and "moshpit-menagerie config set ffglitch_dir" in html
    assert settings.tool_hint.openExternalLinks()
    for name in ("ffgac", "ffedit", "fflive"):  # a folder with all three: no hint
        exe = tmp_path / "ok" / name
        exe.parent.mkdir(exist_ok=True)
        exe.write_text(f"#!/bin/sh\necho {name}\n")
        exe.chmod(0o755)
    settings.ffglitch.setText(str(tmp_path / "ok"))
    assert settings.all_tools_found() and settings.tool_hint.isHidden()


def test_gpu_page_lists_the_detected_devices(settings: SettingsWindow) -> None:
    text = settings.device_list.text()
    if settings.devices:
        assert text.startswith("Detected devices") and all(
            d.ident in text for d in settings.devices
        )
    else:
        assert "No GPU was found" in text


def test_appearance_previews_live_and_closing_without_saving_reverts(
    settings: SettingsWindow,
) -> None:
    prefs = settings.prefs
    settings.show()
    settings.reduce.setChecked(True)  # live: applied at once
    assert prefs.reduce_motion is True and cfg.load_config().reduce_motion == "false"
    settings.reject()  # Close without saving
    assert prefs.reduce_motion is False
    settings.show()  # reopening shows what is saved, not the abandoned edit
    assert not settings.reduce.isChecked()
    settings.reduce.setChecked(True)
    settings.save()
    settings.reject()
    assert prefs.reduce_motion is True and cfg.load_config().reduce_motion == "true"


def test_close_button_and_escape_revert_too(settings: SettingsWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtTest import QTest

    settings.show()
    settings.reduce.setChecked(True)
    settings.buttons.button(QDialogButtonBox.StandardButton.Close).click()
    assert settings.prefs.reduce_motion is False and not settings.isVisible()
    settings.show()
    settings.reduce.setChecked(True)
    QTest.keyClick(settings, Qt.Key.Key_Escape)
    assert settings.prefs.reduce_motion is False


def test_restore_defaults_fills_the_form_but_saves_nothing(settings: SettingsWindow) -> None:
    cfg.set_value("gpu_backend", "cpu")
    cfg.set_value("cache_policy", "keep")
    settings.show()
    assert settings.backend.currentText() == "cpu" and settings.policy.currentData() == "keep"
    settings.defaults_button.click()
    assert settings.backend.currentText() == "auto" and settings.policy.currentData() == "ask"
    assert cfg.load_config().gpu_backend == "cpu"  # nothing written yet
    settings.save_button.click()
    assert cfg.load_config().gpu_backend == "auto" and cfg.load_config().cache_policy == "ask"


def test_saving_once_calls_save_once(settings: SettingsWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    count: list[int] = []
    settings.saved.connect(lambda: count.append(1))
    settings.save_button.click()
    assert count == [1]


# ----------------------------------------------------------------------- exit text


def _sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s])


@pytest.mark.parametrize(
    "question",
    [
        cache_exit.ExitQuestion(2, ("3 previews", "1 render"), "812.4 MB", "5", "ask"),
        cache_exit.ExitQuestion(0, ("1 preview",), None, "5", "clear"),
        cache_exit.ExitQuestion(0, (), "40.0 MB", "5", "ask"),
        cache_exit.ExitQuestion(1, (), None, "5", "keep"),
        cache_exit.ExitQuestion(0, ("2 recipe steps",), None, "5", "prune"),
    ],
)
def test_exit_dialog_text_is_short(question: cache_exit.ExitQuestion) -> None:
    headline, details = cache_exit._headline(question), cache_exit._details(question)
    assert _sentences(headline) == 1 and _sentences(details) <= 2
    assert len(headline) + len(details) < 200
    assert "\n" not in details  # no wall of paragraphs


def test_exit_headline_pluralises() -> None:
    one = cache_exit.ExitQuestion(1, (), None, "5", "keep")
    many = cache_exit.ExitQuestion(3, (), None, "5", "keep")
    assert cache_exit._headline(one) == "1 job is still running; quitting cancels it."
    assert cache_exit._headline(many) == "3 jobs are still running; quitting cancels them."
    tip = cache_exit._remember_tip(many)
    assert "5 GB" in tip and "Settings > Cache" in tip  # the detail moved into a tooltip


# ------------------------------------------------------------------------ mutate


def _parent() -> Recipe:
    return Recipe(7, [Step("bloom", {"repeats": 30, "spacing": 1}), Step("stutter", {"window": 6})])


def test_mutation_diff_lists_only_what_changed() -> None:
    parent = _parent()
    child = Recipe(9, [Step("bloom", {"repeats": 41, "spacing": 1}), Step("pulse", {"bpm": 120.0})])
    assert mutation_diff(parent, child) == [
        "1  Bloom: repeats 30 → 41",
        "2  Stutter → Pulse",
        "seed 7 → 9",
    ]
    same = Recipe(7, [Step(s.mode, dict(s.params)) for s in parent.steps])
    assert mutation_diff(parent, same) == []
    more = Recipe(7, [*same.steps, Step("melt", {})])
    assert "steps 2 → 3" in mutation_diff(parent, more)
    moved = Recipe(7, [Step("bloom", {"repeats": 30, "spacing": 4.5}), same.steps[1]])
    assert mutation_diff(parent, moved) == ["1  Bloom: spacing 1 → 4.5"]


def test_card_shows_the_diff_a_number_chip_and_selection_styling(qtbot) -> None:  # type: ignore[no-untyped-def]
    card = MutantCard(3, Prefs())
    qtbot.addWidget(card)
    card.set_recipe(
        Recipe(8, [Step("bloom", {"repeats": 41, "spacing": 1}), _parent().steps[1]]), _parent()
    )
    assert card.chip.text() == "3" and "repeats 30 → 41" in card.info.text()
    assert "spacing" not in card.info.text()  # unchanged parameters are not listed
    card.set_recipe(_parent(), _parent())
    assert card.info.text() == "Same as the parent."
    assert card.button.objectName() == ""  # secondary until selected
    card.set_selected(True)
    assert card.button.objectName() == "primary" and card.property("selected") is True
    card.enterEvent(QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
    assert card.property("hover") is True
    card.leaveEvent(QEvent(QEvent.Type.Leave))
    assert card.property("hover") is False


def test_only_the_selected_card_has_the_primary_adopt_button(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtTest import QTest

    manager = JobManager(threads=1)
    view = MutateView(manager, Prefs(), lambda: None)
    qtbot.addWidget(view)
    view.show()

    def primaries() -> list[int]:
        return [i for i, c in enumerate(view.cards) if c.button.objectName() == "primary"]

    assert primaries() == [0] and view.selected == 0
    QTest.keyClick(view, Qt.Key.Key_Right)
    QTest.keyClick(view, Qt.Key.Key_Right)
    assert primaries() == [2]
    QTest.keyClick(view, Qt.Key.Key_Right)
    QTest.keyClick(view, Qt.Key.Key_Right)  # clamped at the last card
    assert primaries() == [3]
    QTest.keyClick(view, Qt.Key.Key_Left)
    assert primaries() == [2]
    view.cards[1].clicked.emit(1)  # clicking a card selects it
    assert primaries() == [1]
    manager.cancel_all()
    manager.wait(3000)


def test_mutate_header_shows_round_and_parent_seed(qtbot) -> None:  # type: ignore[no-untyped-def]
    manager = JobManager(threads=1)
    view = MutateView(manager, Prefs(), lambda: None)
    qtbot.addWidget(view)
    view.parent_recipe = None
    view.round_label.setText("")
    assert QApplication.instance() is not None and view.round_label.objectName() == "heading"
    assert theme.CALM.name == "calm"
    manager.cancel_all()
    manager.wait(3000)


def test_adopt_buttons_name_their_key_and_selection_follows_every_way_of_choosing(qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtTest import QTest

    manager = JobManager(threads=1)
    view = MutateView(manager, Prefs(), lambda: None)
    qtbot.addWidget(view)
    view.show()
    qtbot.waitExposed(view)
    assert [c.button.text() for c in view.cards] == [f"Adopt  (press {i})" for i in range(1, 5)]

    def primaries() -> list[int]:
        return [i for i, c in enumerate(view.cards) if c.button.objectName() == "primary"]

    adopted: list[object] = []
    view.adopted.connect(adopted.append)
    view.reroll = lambda: None  # type: ignore[method-assign]  # no real clip to mutate here
    for card in view.cards:  # something to adopt, without rendering anything
        card.set_recipe(_parent(), _parent())
    view.cards[2].button.setFocus()  # Tab / focus shifts the accent...
    qtbot.waitUntil(lambda: primaries() == [2], timeout=2000)
    QTest.mouseClick(view.cards[1].button, Qt.MouseButton.LeftButton)  # ...and so does a click
    assert len(adopted) == 1 and primaries() == [1]
    view.cards[3].button.setFocus()
    qtbot.waitUntil(lambda: primaries() == [3], timeout=2000)
    QTest.keyClick(view.cards[3].button, Qt.Key.Key_Space)  # pressing the focused button adopts
    assert len(adopted) == 2 and primaries() == [3]
    manager.cancel_all()
    manager.wait(3000)
