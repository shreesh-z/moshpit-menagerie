"""Mode picker: Classic / Vector / Transfer tabs list the registered modes; Random lists the
randomizers.  Hovering a mode shows its docstring (what it looks like, why it happens, params).
"""

from __future__ import annotations

import html
import sys

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.modes.base import Mode, all_modes

CATEGORIES = ("classic", "vector", "transfer", "random")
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


def mode_tooltip(mode: Mode) -> str:
    """The mode's module docstring as a readable tooltip."""
    doc = (sys.modules[type(mode).__module__].__doc__ or mode.name).strip()
    return "<p>" + html.escape(doc).replace("\n\n", "</p><p>").replace("\n", "<br>") + "</p>"


class ModePicker(QWidget):
    """See the module docstring."""

    modeChosen = Signal(str)  # a mode to add as a step
    randomChosen = Signal(str)  # a randomizer key

    def __init__(self) -> None:
        super().__init__()
        self.tabs = QTabBar()
        self.tabs.setExpanding(True)
        self.tabs.setUsesScrollButtons(False)
        for category in CATEGORIES:
            self.tabs.addTab(category.capitalize())
        self.list = QListWidget()
        self.list.setMinimumHeight(5 * 44 + 8)  # five rows (28 px item + 16 px padding each)
        self.add = QPushButton("Add step")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.add)
        self.tabs.currentChanged.connect(self._fill)
        self.add.clicked.connect(self._choose)
        self.list.itemActivated.connect(lambda _i: self._choose())
        self.list.itemDoubleClicked.connect(lambda _i: self._choose())
        self._fill(0)

    def category(self) -> str:
        return CATEGORIES[self.tabs.currentIndex()]

    def select_category(self, name: str) -> None:
        self.tabs.setCurrentIndex(CATEGORIES.index(name))

    def current_key(self) -> str | None:
        item = self.list.currentItem()
        return item.data(0x0100) if item else None  # Qt.UserRole

    def _fill(self, index: int) -> None:
        self.list.clear()
        category = CATEGORIES[index]
        if category == "random":
            for key, label in RANDOMIZERS.items():
                self._item(label, key, RANDOM_TIPS[key])
            self.add.setText("Roll")
        else:
            for mode in all_modes():
                if mode.category == category:
                    self._item(mode.name, mode.name, mode_tooltip(mode))
            self.add.setText("Add step")
        self.list.setCurrentRow(0)

    def _item(self, label: str, key: str, tip: str) -> None:
        item = QListWidgetItem(label)
        item.setData(0x0100, key)
        item.setToolTip(tip)
        self.list.addItem(item)

    def _choose(self) -> None:
        key = self.current_key()
        if key is None:
            return
        (self.randomChosen if self.category() == "random" else self.modeChosen).emit(key)
