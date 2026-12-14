"""The Mutate view: four mutated variants of the current recipe, previewed side by side.

Pick the one you like (Adopt, or press 1-4) and it becomes the current recipe *and* the parent of
four new mutants, so you can keep evolving.  "Mutate again" re-rolls from the same parent.
Previews are rendered on the 480p proxy in the job pool (the same cached renders as the main
window), so adopting a mutant costs nothing extra.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.core import preview
from moshpit_menagerie.core.recipe import Recipe
from moshpit_menagerie.gui.jobs import Job, JobContext, JobManager, JobState
from moshpit_menagerie.gui.player import BaseVideo, make_video
from moshpit_menagerie.gui.theme import Prefs
from moshpit_menagerie.modes import random as rnd

COUNT = 4


def describe(recipe: Recipe) -> str:
    """One line per step: ``mode  k=v k=v`` (regions omitted)."""
    lines = []
    for step in recipe.steps[:4]:
        shown = ", ".join(f"{k}={v}" for k, v in step.params.items() if k != "regions" and v != "")
        lines.append(f"{step.mode}: {shown[:70]}")
    return "\n".join(lines) + ("\n..." if len(recipe.steps) > 4 else "")


class MutantCard(QFrame):
    """One mutant: looping preview, its parameters, and an Adopt button."""

    adopt = Signal(object)  # Recipe

    def __init__(self, number: int, prefs: Prefs) -> None:
        super().__init__()
        self.number, self.prefs = number, prefs
        self.setObjectName("card")
        self.recipe: Recipe | None = None
        self.video: BaseVideo = make_video(loop=True)
        self.status = QLabel("waiting...")
        self.status.setWordWrap(True)
        self.info = QLabel()
        self.info.setObjectName("hint")
        self.info.setWordWrap(True)
        self.button = QPushButton(f"Adopt  ({number})")
        self.button.setObjectName("primary")
        self.button.setEnabled(False)
        layout = QVBoxLayout(self)
        layout.addWidget(self.video, 1)
        layout.addWidget(self.status)
        layout.addWidget(self.info)
        layout.addWidget(self.button)
        self.button.clicked.connect(self._adopt)
        self.video.errorOccurred.connect(self.status.setText)

    def set_recipe(self, recipe: Recipe) -> None:
        self.recipe = recipe
        self.info.setText(describe(recipe))
        self.status.setText("rendering preview...")
        self.button.setEnabled(True)  # adopting before the preview is ready is fine

    def set_preview(self, video: Path) -> None:
        self.status.setText(
            "ready" + (" (paused: reduce motion)" if self.prefs.reduce_motion else "")
        )
        self.video.load(video, start=0.0, paused=self.prefs.reduce_motion)

    def set_failed(self, message: str) -> None:
        self.status.setText(f"preview failed: {message}")

    def _adopt(self) -> None:
        if self.recipe is not None:
            self.adopt.emit(self.recipe)


class MutateView(QWidget):
    """See the module docstring."""

    adopted = Signal(object)  # Recipe
    status = Signal(str)

    def __init__(
        self,
        jobs: JobManager,
        prefs: Prefs,
        ffglitch_dir: Callable[[], str | None],
        categories: Callable[[], tuple[str, ...]] = lambda: ("classic", "vector", "transfer"),
    ) -> None:
        super().__init__()
        self.jobs, self.prefs, self.ffglitch_dir, self.categories = (
            jobs,
            prefs,
            ffglitch_dir,
            categories,
        )
        self.setWindowTitle("Moshpit Menagerie - mutate")
        self.resize(1280, 560)
        self.parent_recipe: Recipe | None = None
        self.round = 0
        self.cards = [MutantCard(i + 1, prefs) for i in range(COUNT)]
        again = QPushButton("Mutate again  (M)")
        close = QPushButton("Close  (Esc)")
        title = QLabel("Pick a mutant to keep; it becomes the parent of the next four.")
        title.setObjectName("title")
        self.sigma_label = QLabel("")
        self.sigma_label.setObjectName("hint")
        top = QHBoxLayout()
        top.addWidget(title, 1)
        top.addWidget(again)
        top.addWidget(close)
        grid = QGridLayout()
        for i, card in enumerate(self.cards):
            grid.addWidget(card, 0, i)
            card.adopt.connect(self._adopt)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(grid, 1)
        layout.addWidget(self.sigma_label)
        again.clicked.connect(self.reroll)
        close.clicked.connect(self.close)

    # ---------------------------------------------------------------- generating

    def start(self, parent: Recipe) -> None:
        """Mutate ``parent`` four ways and render their previews."""
        self.parent_recipe = parent
        self.round = 0
        self.reroll()

    def reroll(self) -> None:
        """Four new mutants of the current parent (new random seed each time)."""
        if self.parent_recipe is None:
            return
        self.round += 1
        seed = int(
            np.random.SeedSequence([self.parent_recipe.seed, self.round]).generate_state(1)[0]
        )
        mutants = rnd.mutants(
            self.parent_recipe, COUNT, seed, ffglitch_dir=self.ffglitch_dir(),
            categories=self.categories(),
        )  # fmt: skip
        self.jobs.cancel_kind("mutant")
        self.sigma_label.setText(
            f"Round {self.round}: parent seed {self.parent_recipe.seed}; jitter 15 % of each "
            "range, 10 % chance of a mode swap per step"
        )
        for card, recipe in zip(self.cards, mutants, strict=True):
            card.set_recipe(recipe)
            self._render(card, recipe, self.round)

    def _render(self, card: MutantCard, recipe: Recipe, generation: int) -> None:
        ffglitch = self.ffglitch_dir()

        def work(ctx: JobContext) -> preview.PreviewResult:
            return preview.render_preview(
                recipe, ffglitch_dir=ffglitch, on_progress=ctx.on_progress, cancel=ctx.cancel
            )

        def done(job: Job) -> None:
            if generation != self.round or card.recipe is not recipe:
                return  # an older round: ignore
            if job.state is JobState.DONE:
                card.set_preview(job.result.video)
            elif job.state is JobState.FAILED:
                card.set_failed(job.error.splitlines()[0] if job.error else "unknown error")

        self.jobs.submit(f"Mutant {card.number} preview", work, kind="mutant", on_done=done)

    def _adopt(self, recipe: Recipe) -> None:
        self.adopted.emit(recipe)
        self.status.emit("Adopted a mutant; here are four new ones.")
        self.parent_recipe = recipe
        self.reroll()

    # -------------------------------------------------------------------- window

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt API)
        key = event.key()
        if Qt.Key.Key_1 <= key <= Qt.Key.Key_4:
            self.cards[key - Qt.Key.Key_1]._adopt()
        elif key == Qt.Key.Key_M:
            self.reroll()
        elif key == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event: object) -> None:  # noqa: N802 (Qt API)
        self.jobs.cancel_kind("mutant")
        for card in self.cards:
            card.video.shutdown()
        super().closeEvent(event)  # type: ignore[arg-type]
