"""Closing the window: one dialog that confirms the quit and settles the cache.

The cache (previews, normalized clips, thumbnails) grows quickly.  Instead of asking every
time, the user picks a standing policy (``cache_policy`` in ``config.toml``; see
``core/config.py``):

``ask``    show the prompt below on exit (the default)
``clear``  empty the cache on exit
``prune``  keep it under ``cache_max_gb`` (and ``cache_max_age_days``), oldest first
``keep``   never touch it

The prompt's "Remember my cache choice" box turns the answer into such a policy, and Settings
has a button that brings the cache question back.  Only the cache folders are ever touched,
never rendered videos or recipes (those live next to the output the user chose).

The same dialog is the "are you sure you want to quit?" check: it is shown whenever jobs are
still running or work has been done in this session (previews, renders, recipe steps), even
when the cache is small or a standing policy means there is no cache question.  Closing a window
that has done nothing stays instant.

The dialog sits behind :class:`ExitPrompts` so tests (and any future non-Qt front end) can
replace them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from PySide6.QtWidgets import QCheckBox, QMessageBox, QWidget

from moshpit_menagerie.core import cache
from moshpit_menagerie.core import config as cfg

log = logging.getLogger("moshpit_menagerie.gui.cache_exit")
QUIET_BYTES = 1 << 20  # a cache smaller than 1 MiB is not worth a question

POLICY_SENTENCE = {
    "clear": "The cache will be cleared (your Settings choice).",
    "prune": "The cache will be trimmed (your Settings choice).",
    "keep": "The cache will be kept (your Settings choice).",
}


@dataclass(frozen=True)
class ExitQuestion:
    """What the exit dialog has to say."""

    running: int  # jobs still running (they would be cancelled)
    work: tuple[str, ...]  # what was done this session, e.g. ("2 previews", "1 render")
    cache_text: str | None  # cache size when the cache question is asked, else None
    limit_gb: str
    policy: str  # the standing cache policy (explains the cache when it is not asked about)


@dataclass(frozen=True)
class ExitAnswer:
    """The user chose to quit; ``clear`` is None when the cache was not part of the question."""

    clear: bool | None
    remember: bool = False


class ExitPrompts:
    """The real dialog (a non-native message box, styled by the active theme)."""

    def confirm_exit(self, parent: QWidget, question: ExitQuestion) -> ExitAnswer | None:
        """Ask whether to quit (and what to do with the cache); ``None`` means keep working."""
        box = QMessageBox(parent)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Quit Moshpit Menagerie?")
        box.setText(_headline(question))
        box.setInformativeText(_details(question))
        asks_cache = question.cache_text is not None
        clear_button = quit_button = None
        remember = QCheckBox("Remember my cache choice")
        if asks_cache:
            clear_button = box.addButton("Quit and clear cache", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Quit and keep cache", QMessageBox.ButtonRole.AcceptRole)
            remember.setToolTip(_remember_tip(question))
            box.setCheckBox(remember)
        else:
            quit_button = box.addButton("Quit", QMessageBox.ButtonRole.AcceptRole)
        stay = box.addButton("Keep working", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(stay)  # Enter must not throw work away
        box.setEscapeButton(stay)
        box.exec()
        clicked = box.clickedButton()
        if clicked is stay or clicked is None:
            return None
        if asks_cache:
            return ExitAnswer(clear=clicked is clear_button, remember=remember.isChecked())
        assert clicked is quit_button
        return ExitAnswer(clear=None)


def _headline(question: ExitQuestion) -> str:
    if question.running:
        n = question.running
        verb, pronoun = ("s are", "them") if n != 1 else (" is", "it")
        return f"{n} job{verb} still running; quitting cancels {pronoun}."
    if question.work:
        return "This session has " + ", ".join(question.work) + "."
    return f"The cache is using {question.cache_text}."


def _details(question: ExitQuestion) -> str:
    """At most two short sentences: what is lost, and what happens to the cache."""
    sentences: list[str] = []
    if question.work or question.running:
        sentences.append(
            "Saved recipes and finished renders stay; previews and unsaved edits are lost."
        )
    if question.cache_text is not None:
        if question.work or question.running:
            sentences.append(f"The cache uses {question.cache_text}; clearing it is safe.")
        else:
            sentences.append("Clearing it is safe: previews are rebuilt when needed.")
    elif question.policy in POLICY_SENTENCE:
        sentences.append(POLICY_SENTENCE[question.policy])
    return " ".join(sentences)


def _remember_tip(question: ExitQuestion) -> str:
    """What "Remember my cache choice" does (kept off the dialog body, in a tooltip)."""
    return (
        "Clear: clear the cache on every exit. Keep: keep it, but trim it to "
        f"{question.limit_gb} GB, oldest first. Change this any time in Settings > Cache."
    )


def ask_exit(
    parent: QWidget, prompts: ExitPrompts, running: int, work: tuple[str, ...]
) -> ExitAnswer | None:
    """Decide whether the window may close; ``None`` means the user chose to keep working.

    When there is nothing to ask (no jobs, no work, nothing worth a cache question) the answer
    is ``ExitAnswer(clear=None)`` without showing anything.  Never raises.
    """
    try:
        config = cfg.load_config()
        size = cache.cache_size() if config.cache_policy == "ask" else 0
    except (cfg.ConfigError, OSError) as exc:
        log.warning("Could not read the cache settings: %s", exc)
        config, size = None, 0
    ask_cache = size >= QUIET_BYTES
    if not (running or work or ask_cache):
        return ExitAnswer(clear=None)
    question = ExitQuestion(
        running=running,
        work=work,
        cache_text=cache.human_size(size) if ask_cache else None,
        limit_gb=config.cache_max_gb if config else "",
        policy=config.cache_policy if config else "",
    )
    return prompts.confirm_exit(parent, question)


def apply_exit(answer: ExitAnswer) -> str:
    """Do what the user's answer or the standing cache policy says; returns a one-line summary.

    Run it after the jobs and mpv have let go of the cache.  Never raises: a problem here must
    not stop the program from closing.
    """
    try:
        config = cfg.load_config()
        if answer.clear is not None:
            return _apply_answer(answer)
        if config.cache_policy == "ask":
            return ""
        return _describe(cache.apply_policy(config))
    except (cfg.ConfigError, OSError) as exc:
        log.warning("Cache cleanup skipped: %s", exc)
        return ""


def _apply_answer(answer: ExitAnswer) -> str:
    if answer.remember:  # the remembered choice becomes a standing policy
        cfg.set_value("cache_policy", "clear" if answer.clear else "prune")
    if answer.clear:
        return _describe(cache.clear_cache())
    if answer.remember:  # a kept cache is still trimmed, or it would grow forever
        return _describe(cache.apply_policy(cfg.load_config()))
    return ""


def _describe(result: cache.PruneResult | None) -> str:
    if result is None or result.removed == 0:
        return ""
    return f"Cache cleanup freed {cache.human_size(result.freed)} ({result.removed} files)."
