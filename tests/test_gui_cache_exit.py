"""Closing the window: the one exit dialog (running jobs, work done, cache) and the policy."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from moshpit_menagerie.core import cache  # noqa: E402
from moshpit_menagerie.core import config as cfg  # noqa: E402
from moshpit_menagerie.core.recipe import Step  # noqa: E402
from moshpit_menagerie.gui.app import MainWindow  # noqa: E402
from moshpit_menagerie.gui.cache_exit import ExitAnswer, ExitPrompts, ExitQuestion  # noqa: E402
from moshpit_menagerie.gui.jobs import JobState  # noqa: E402
from moshpit_menagerie.gui.settings import SettingsWindow  # noqa: E402
from moshpit_menagerie.gui.theme import Prefs  # noqa: E402


class FakePrompts(ExitPrompts):
    """Records the questions and answers from a script (``None`` = keep working)."""

    def __init__(self, answer: ExitAnswer | None = None, stay: bool = False) -> None:
        self.answer, self.stay = answer, stay
        self.questions: list[ExitQuestion] = []

    def confirm_exit(self, parent, question):  # type: ignore[no-untyped-def]
        self.questions.append(question)
        return None if self.stay else self.answer


@pytest.fixture
def cache_root(tmp_path: Path) -> Path:
    cfg.set_value("cache_dir", str(tmp_path / "cache"))
    return tmp_path / "cache"


def fill(root: Path, size: int = 2 << 20, name: str = "a.mp4") -> Path:
    path = root / "previews" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return path


@pytest.fixture
def window(qtbot, cache_root: Path) -> Iterator[MainWindow]:  # type: ignore[no-untyped-def]
    cfg.set_value("gpu_backend", "cpu")
    w = MainWindow(Prefs())
    qtbot.addWidget(w)
    w.show()
    yield w


def test_small_cache_is_not_worth_a_prompt(window: MainWindow, cache_root: Path) -> None:
    fill(cache_root, size=1000)
    prompts = window.exit_prompts = FakePrompts()
    assert window.close() and not prompts.questions  # nothing done, nothing to clear: no dialog


def test_ask_policy_clear_this_time_keeps_asking(window: MainWindow, cache_root: Path) -> None:
    path = fill(cache_root)
    prompts = window.exit_prompts = FakePrompts(ExitAnswer(clear=True, remember=False))
    window.close()
    assert len(prompts.questions) == 1 and not path.exists()
    assert cfg.load_config().cache_policy == "ask"


def test_keep_this_time_changes_nothing(window: MainWindow, cache_root: Path) -> None:
    path = fill(cache_root)
    window.exit_prompts = FakePrompts(ExitAnswer(clear=False, remember=False))
    window.close()
    assert path.exists() and cfg.load_config().cache_policy == "ask"


def test_dont_ask_again_with_clear_becomes_the_clear_policy(
    window: MainWindow, cache_root: Path
) -> None:
    path = fill(cache_root)
    window.exit_prompts = FakePrompts(ExitAnswer(clear=True, remember=True))
    window.close()
    assert not path.exists() and cfg.load_config().cache_policy == "clear"


def test_dont_ask_again_with_keep_becomes_auto_trim(window: MainWindow, cache_root: Path) -> None:
    old = fill(cache_root, name="old.mp4")
    os.utime(old, (1, 1))
    cfg.set_value("cache_max_gb", "0.001")  # ~1 MB: the 2 MB file is over the limit
    window.exit_prompts = FakePrompts(ExitAnswer(clear=False, remember=True))
    window.close()
    assert cfg.load_config().cache_policy == "prune" and not old.exists()


@pytest.mark.parametrize("policy", ["clear", "prune", "keep"])
def test_standing_policies_never_prompt(window: MainWindow, cache_root: Path, policy: str) -> None:
    path = fill(cache_root)
    cfg.set_value("cache_policy", policy)
    cfg.set_value("cache_max_gb", "0.001")
    prompts = window.exit_prompts = FakePrompts()
    window.close()
    assert not prompts.questions
    assert path.exists() == (policy == "keep")


def test_running_jobs_can_stop_the_quit(window: MainWindow, cache_root: Path, qtbot) -> None:  # type: ignore[no-untyped-def]
    path = fill(cache_root)
    gate = threading.Event()
    job = window.jobs.submit("busy", lambda ctx: gate.wait(10))
    qtbot.waitUntil(lambda: bool(window.jobs.active()), timeout=5000)
    prompts = window.exit_prompts = FakePrompts(stay=True)
    window.close()
    assert len(prompts.questions) == 1 and prompts.questions[0].running == 1
    assert window.isVisible() and path.exists() and not job.state.finished
    prompts.stay, prompts.answer = False, ExitAnswer(clear=False)
    gate.set()
    window.close()
    assert not window.isVisible()


def test_work_done_makes_the_dialog_an_are_you_sure(window: MainWindow, cache_root: Path) -> None:
    window.steps.append(Step("melt", {}))  # something to lose, and a tiny (silent) cache
    fill(cache_root, size=10)
    prompts = window.exit_prompts = FakePrompts(stay=True)
    window.close()
    question = prompts.questions[0]
    assert window.isVisible() and question.cache_text is None
    assert question.work == ("1 recipe step",)
    prompts.stay, prompts.answer = False, ExitAnswer(clear=None)
    assert window.close() and not window.isVisible()


def test_work_done_still_confirms_under_a_standing_policy(
    window: MainWindow, cache_root: Path
) -> None:
    path = fill(cache_root)
    cfg.set_value("cache_policy", "keep")
    window.steps.append(Step("melt", {}))
    prompts = window.exit_prompts = FakePrompts(stay=True)
    window.close()
    assert window.isVisible() and prompts.questions[0].policy == "keep" and path.exists()
    prompts.stay, prompts.answer = False, ExitAnswer(clear=None)
    window.close()
    assert path.exists()  # the policy (keep) is applied, not the dialog


def test_finished_jobs_count_as_work(window: MainWindow, qtbot) -> None:  # type: ignore[no-untyped-def]
    assert window.work_done() == ()
    job = window.jobs.submit("p", lambda ctx: None, kind="preview")
    qtbot.waitUntil(lambda: job.state is JobState.DONE, timeout=5000)
    assert window.work_done() == ("1 preview",)
    window.exit_prompts = FakePrompts(ExitAnswer(clear=None))  # teardown closes the window


def test_settings_page_shows_policy_and_can_bring_the_prompt_back(qtbot) -> None:  # type: ignore[no-untyped-def]
    cfg.set_value("cache_policy", "clear")
    page = SettingsWindow(Prefs())
    qtbot.addWidget(page)
    page.show()
    assert page.policy.currentData() == "clear" and not page.reprompt_button.isHidden()
    page.reprompt_button.click()
    assert cfg.load_config().cache_policy == "ask" and page.reprompt_button.isHidden()


def test_settings_page_saves_the_policy_and_limits(qtbot) -> None:  # type: ignore[no-untyped-def]
    page = SettingsWindow(Prefs())
    qtbot.addWidget(page)
    page.show()
    assert not page.max_gb.isEnabled()  # limits only matter for auto-trim
    page.policy.setCurrentIndex(page.policy.findData("prune"))
    assert page.max_gb.isEnabled()
    page.max_gb.setValue(5.0)
    page.max_age.setValue(30)
    page.save()
    config = cfg.load_config()
    assert (config.cache_policy, config.cache_max_gb, config.cache_max_age_days) == (
        "prune",
        "5",
        "30",
    )
    assert cache.GIB == 1 << 30
