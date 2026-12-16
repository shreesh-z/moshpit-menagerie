"""Mode picker: an "Add mosh effect" button that opens the searchable chooser, and a "Random" menu.

The randomizers (dice, Markov, logistic, predator-prey, mutate) never render directly; they
produce recipes, so they live in a menu next to the button instead of pretending to be modes.
Signals: :attr:`ModePicker.modeChosen` (a mode to add as a step) and
:attr:`ModePicker.randomChosen` (a randomizer key).
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QToolButton, QWidget

from moshpit_menagerie.gui.icons import set_icon
from moshpit_menagerie.gui.step_chooser import CATEGORIES, StepChooser

RANDOMIZERS = {
    "dice": "Chaos dice  (D)",
    "markov": "Markov schedule",
    "logistic": "Logistic chaos",
    "predator_prey": "Predator-prey",
    "mutate": "Mutate  (M)",
}
RANDOM_TIPS = {
    "dice": "1-3 random modes with parameters sampled from their ranges.",
    "markov": "Cuts the timeline into segments; a Markov chain picks each segment's mode.",
    "logistic": "Intensity follows the logistic map: order, period doubling, chaos.",
    "predator_prey": "Lotka-Volterra boom-and-bust glitch cycles.",
    "mutate": "Four mutated variants of the current recipe to choose from.",
}


class ModePicker(QWidget):
    """See the module docstring."""

    modeChosen = Signal(str)  # a mode to add as a step
    randomChosen = Signal(str)  # a randomizer key

    def __init__(self, usable: Callable[[], tuple[str, ...]] = lambda: CATEGORIES) -> None:
        super().__init__()
        self.add = QPushButton("Add mosh effect")
        set_icon(self.add, "plus")
        self.add.setToolTip("Choose a datamosh effect to add to the recipe")
        self.random = QToolButton()
        self.random.setText("Random")
        set_icon(self.random, "dice-5")
        self.random.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.random.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.random.setObjectName("outlined")
        self.random.setToolTip("Roll a random recipe")
        self.menu = QMenu(self.random)
        self.random_actions: dict[str, QAction] = {}
        for key, label in RANDOMIZERS.items():
            action = self.menu.addAction(label)
            action.setToolTip(RANDOM_TIPS[key])
            action.triggered.connect(lambda _c=False, k=key: self.randomChosen.emit(k))
            self.random_actions[key] = action
        self.random.setMenu(self.menu)
        self.chooser = StepChooser(usable, self)
        self.chooser.chosen.connect(self.modeChosen)
        self.add.clicked.connect(self.open_chooser)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.add, 1)
        layout.addWidget(self.random)

    def open_chooser(self) -> None:
        """Show the searchable mode list under the Add mosh effect button."""
        self.chooser.open_below(self.add)
