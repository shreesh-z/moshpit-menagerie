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
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QEnterEvent, QKeyEvent, QMouseEvent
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
from moshpit_menagerie.gui.naming import display_name, short_value
from moshpit_menagerie.gui.player import BaseVideo, make_video
from moshpit_menagerie.gui.theme import Prefs
from moshpit_menagerie.modes import random as rnd

COUNT = 4


def describe(recipe: Recipe) -> str:
    """One line per step: ``mode  k=v k=v`` (regions omitted)."""
    lines = []
    for step in recipe.steps[:4]:
        shown = ", ".join(f"{k}={v}" for k, v in step.params.items() if k != "regions" and v != "")
        lines.append(f"{display_name(step.mode)}: {shown[:70]}")
    return "\n".join(lines) + ("\n..." if len(recipe.steps) > 4 else "")


def mutation_diff(parent: Recipe, child: Recipe) -> list[str]:
    """What the mutant changed, one line per changed step: ``2  Bloom: repeats 30 → 41``.

    Only differences are listed: parameters whose value moved (old → new), a swapped mode
    (``Bloom → Stutter``) and a new render seed.  An empty list means "same as the parent".
    """
    lines: list[str] = []
    for index, (old, new) in enumerate(zip(parent.steps, child.steps, strict=False), start=1):
        if old.mode != new.mode:
            lines.append(f"{index}  {display_name(old.mode)} → {display_name(new.mode)}")
            continue
        moved = []
        for name in new.params:
            before, after = old.params.get(name), new.params.get(name)
            if before != after:
                moved.append(
                    f"{name.replace('_', ' ')} {short_value(before)} → {short_value(after)}"
                )
        if moved:
            lines.append(f"{index}  {display_name(new.mode)}: " + ", ".join(moved))
    if len(child.steps) != len(parent.steps):
        lines.append(f"steps {len(parent.steps)} → {len(child.steps)}")
    if parent.seed != child.seed:
        lines.append(f"seed {parent.seed} → {child.seed}")
    return lines


class MutantCard(QFrame):
    """One mutant: number chip, looping preview, what changed, and an Adopt button.

    The card under the mouse has a light border (``hover``); the keyboard-selected card has an
    accent border and the only *primary* Adopt button (``selected``).
    """

    adopt = Signal(object)  # Recipe
    clicked = Signal(int)  # card index: select it

    def __init__(self, number: int, prefs: Prefs) -> None:
        super().__init__()
        self.number, self.prefs = number, prefs
        self.setObjectName("card")
        self.setProperty("hover", False)
        self.setProperty("selected", False)
        self.recipe: Recipe | None = None
        self.video: BaseVideo = make_video(loop=True)
        self.chip = QLabel(str(number))
        self.chip.setObjectName("chip")
        self.chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.chip.setFixedSize(28, 28)
        self.chip.setAccessibleName(f"Mutant {number}")
        self.status = QLabel("waiting...")
        self.status.setObjectName("caption")
        self.status.setWordWrap(True)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.button = QPushButton(f"Adopt  (press {number})")
        self.button.setEnabled(False)
        head = QHBoxLayout()
        head.addWidget(self.chip)
        head.addWidget(self.status, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addWidget(self.video, 1)
        layout.addWidget(self.info)
        layout.addWidget(self.button)
        self.button.clicked.connect(self._adopt)
        self.button.installEventFilter(self)  # focusing the button selects the card
        self.video.errorOccurred.connect(self.status.setText)
        self.set_selected(False)

    def _restyle(self) -> None:
        for widget in (self, self.button):
            widget.style().unpolish(widget)
            widget.style().polish(widget)

    def set_selected(self, selected: bool) -> None:
        """Select the card: accent border and a primary Adopt button (secondary otherwise)."""
        self.setProperty("selected", selected)
        self.button.setObjectName("primary" if selected else "")
        self._restyle()

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802 (Qt API)
        self.setProperty("hover", True)
        self._restyle()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802 (Qt API)
        self.setProperty("hover", False)
        self._restyle()
        super().leaveEvent(event)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt API)
        """Tabbing to (or clicking) the Adopt button makes this the selected card."""
        if obj is self.button and event.type() in (
            QEvent.Type.FocusIn,
            QEvent.Type.MouseButtonPress,
        ):
            self.clicked.emit(self.number - 1)
        return False

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802 (Qt API)
        self.clicked.emit(self.number - 1)
        super().mousePressEvent(event)

    def set_recipe(self, recipe: Recipe, parent: Recipe | None = None) -> None:
        self.recipe = recipe
        lines = mutation_diff(parent, recipe) if parent is not None else []
        self.info.setText("\n".join(lines) if lines else "Same as the parent.")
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
        self.clicked.emit(self.number - 1)  # the accent follows whatever was chosen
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
        self.selected = 0
        again = QPushButton("Mutate again  (M)")
        close = QPushButton("Close  (Esc)")
        title = QLabel("Pick a mutant to keep")
        title.setObjectName("title")
        self.round_label = QLabel("")  # "Round 2 · parent seed 4242"
        self.round_label.setObjectName("heading")
        subtitle = QLabel("The one you adopt becomes the parent of the next four.")
        subtitle.setObjectName("caption")
        self.sigma_label = QLabel("")
        self.sigma_label.setObjectName("hint")
        heads = QVBoxLayout()
        heads.setSpacing(2)
        heads.addWidget(title)
        heads.addWidget(self.round_label)
        heads.addWidget(subtitle)
        top = QHBoxLayout()
        top.addLayout(heads, 1)
        top.addWidget(again, 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        grid = QGridLayout()
        for i, card in enumerate(self.cards):
            grid.addWidget(card, 0, i)
            card.adopt.connect(self._adopt)
            card.clicked.connect(self.select)
        self.select(0)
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
        self.round_label.setText(f"Round {self.round}  ·  parent seed {self.parent_recipe.seed}")
        self.sigma_label.setText(
            "Each card lists only what changed (old → new). Jitter is 15 % of each range, "
            "with a 10 % chance of a mode swap per step."
        )
        for card, recipe in zip(self.cards, mutants, strict=True):
            card.set_recipe(recipe, self.parent_recipe)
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

    def select(self, index: int) -> None:
        """Move the keyboard selection to card ``index`` (its Adopt button becomes primary)."""
        self.selected = min(max(index, 0), len(self.cards) - 1)
        for i, card in enumerate(self.cards):
            card.set_selected(i == self.selected)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt API)
        key = event.key()
        if Qt.Key.Key_1 <= key <= Qt.Key.Key_4:
            self.select(key - Qt.Key.Key_1)
            self.cards[key - Qt.Key.Key_1]._adopt()
        elif key == Qt.Key.Key_Left:
            self.select(self.selected - 1)
        elif key == Qt.Key.Key_Right:
            self.select(self.selected + 1)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.cards[self.selected]._adopt()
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
