from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402

from moshpit_menagerie.core import config as cfg  # noqa: E402
from moshpit_menagerie.core import preview  # noqa: E402
from moshpit_menagerie.gui import mutate_view  # noqa: E402
from moshpit_menagerie.gui.app import MainWindow  # noqa: E402
from moshpit_menagerie.gui.mutate_view import COUNT, describe  # noqa: E402
from moshpit_menagerie.gui.theme import Prefs  # noqa: E402

LONG = 90_000


@pytest.fixture
def window(qtbot, clip_a: Path) -> Iterator[MainWindow]:  # type: ignore[no-untyped-def]
    cfg.set_value("gpu_backend", "cpu")
    w = MainWindow(Prefs())
    w._debounce.setInterval(30)
    qtbot.addWidget(w)
    w.show()
    w.open_file(clip_a)
    qtbot.waitUntil(lambda: w.plain_video is not None, timeout=LONG)
    w.add_step("bloom")
    w.add_step("stutter")
    qtbot.waitUntil(
        lambda: w.preview_result is not None and not w.jobs.active("preview"), timeout=LONG
    )
    yield w
    if w.mutate_view is not None:
        w.mutate_view.close()
    w.jobs.cancel_all()
    w.jobs.wait(15000)


def ready(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    view = window.mutate_view
    assert view is not None
    qtbot.waitUntil(
        lambda: all(c.status.text().startswith("ready") for c in view.cards), timeout=LONG
    )


def test_four_distinct_mutants_render_side_by_side(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.open_mutate()
    view = window.mutate_view
    assert view is not None and view.isVisible() and len(view.cards) == COUNT == 4
    ready(window, qtbot)
    recipes = [c.recipe for c in view.cards]
    assert all(r is not None for r in recipes)
    assert len({r.to_toml() for r in recipes if r}) == 4  # all different
    assert all(
        r.meta["generator"] == "mutate" and r.meta["parent_seed"] == window.seed
        for r in recipes
        if r
    )
    assert all(c.button.isEnabled() and c.info.text() for c in view.cards)
    for card in view.cards:
        assert card.video.duration() > 0  # the preview was really loaded


def test_adopting_a_mutant_replaces_the_recipe_and_starts_a_new_round(
    window: MainWindow, qtbot
) -> None:  # type: ignore[no-untyped-def]
    window.open_mutate()
    ready(window, qtbot)
    view = window.mutate_view
    assert view is not None
    chosen = view.cards[2].recipe
    assert chosen is not None
    first_round = [c.recipe for c in view.cards]
    view.cards[2].button.click()
    assert [(s.mode, s.params) for s in window.steps] == [(s.mode, s.params) for s in chosen.steps]
    assert window.seed == chosen.seed
    assert (
        view.parent_recipe is chosen and view.round == 2
    )  # the next four descend from the adopted one
    ready(window, qtbot)
    assert all(
        c.recipe is not None and c.recipe is not old
        for c, old in zip(view.cards, first_round, strict=True)
    )
    assert all(c.recipe.meta["parent_seed"] == chosen.seed for c in view.cards if c.recipe)  # type: ignore[union-attr]
    qtbot.waitUntil(
        lambda: window.preview_result is not None and not window.jobs.active("preview"),
        timeout=LONG,
    )


def test_adopted_mutant_previews_are_already_cached(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.open_mutate()
    ready(window, qtbot)
    view = window.mutate_view
    assert view is not None and view.cards[0].recipe is not None
    recipe = view.cards[0].recipe
    again = preview.render_preview(recipe)  # what the main window will ask for after adopting
    assert again.cached and again.seconds == 0.0


def test_keys_and_reroll(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.open_mutate()
    ready(window, qtbot)
    view = window.mutate_view
    assert view is not None
    before = [c.recipe.to_toml() for c in view.cards if c.recipe]
    qtbot.keyClick(view, Qt.Key.Key_M)  # mutate again from the same parent
    assert view.round == 2 and view.parent_recipe is not None
    ready(window, qtbot)
    assert [c.recipe.to_toml() for c in view.cards if c.recipe] != before
    target = view.cards[3].recipe
    qtbot.keyClick(view, Qt.Key.Key_4)  # adopt with the keyboard
    assert target is not None and window.seed == target.seed
    ready(window, qtbot)
    qtbot.keyClick(view, Qt.Key.Key_Escape)
    assert not view.isVisible()


def test_mutating_needs_a_recipe(window: MainWindow) -> None:
    window.steps = []
    window.open_mutate()
    assert window.mutate_view is None and "Add at least one step" in window.status_label.text()
    assert window.status_label.property("kind") == "error"


def test_a_failing_preview_is_shown_on_its_card_not_raised(
    window: MainWindow, qtbot, monkeypatch
) -> None:  # type: ignore[no-untyped-def]
    def broken(recipe, **kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("encoder on fire\nmore details")

    monkeypatch.setattr(mutate_view.preview, "render_preview", broken)
    window.open_mutate()
    view = window.mutate_view
    assert view is not None
    qtbot.waitUntil(
        lambda: all("preview failed" in c.status.text() for c in view.cards), timeout=LONG
    )
    assert (
        "encoder on fire" in view.cards[0].status.text()
        and "more details" not in view.cards[0].status.text()
    )
    assert all(
        c.button.isEnabled() for c in view.cards
    )  # you can still adopt a recipe whose preview failed


def test_stale_results_from_an_older_round_are_ignored(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.open_mutate()
    view = window.mutate_view
    assert view is not None
    view.reroll()
    view.reroll()
    ready(window, qtbot)
    assert view.round == 3
    assert all(c.status.text().startswith("ready") for c in view.cards)


def test_reduce_motion_keeps_the_previews_paused(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.prefs.set_reduce_motion(True)
    window.open_mutate()
    ready(window, qtbot)
    view = window.mutate_view
    assert view is not None
    assert all(not c.video.is_playing() and "reduce motion" in c.status.text() for c in view.cards)


def test_only_runnable_modes_are_offered_without_ffglitch(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    window.open_mutate()
    ready(window, qtbot)
    view = window.mutate_view
    assert view is not None and window.usable_categories() == ("classic",)
    from moshpit_menagerie.modes.base import get_mode

    for _ in range(4):
        view.reroll()
        for card in view.cards:
            assert card.recipe and all(
                get_mode(s.mode).category == "classic" for s in card.recipe.steps
            )


def test_describe_summarises_steps() -> None:
    from moshpit_menagerie.core.recipe import Recipe, Step

    recipe = Recipe(0, [Step("bloom", {"repeats": 3, "regions": [[1, 2]], "clip": ""})])
    assert describe(recipe) == "bloom: repeats=3"
    assert describe(Recipe(0, [Step("bloom", {}) for _ in range(6)])).endswith("\n...")
