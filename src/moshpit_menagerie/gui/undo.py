"""Undo/redo for the recipe being edited.

Every edit that changes the recipe (add, remove, move or duplicate a step, a parameter or
region, the seed, codec or quality, a dice roll, an adopted mutant, a loaded recipe) is recorded
as a :class:`StateCommand` holding the whole recipe state before and after.  Snapshots are
tiny (a few dicts), which keeps this much simpler than one command class per kind of edit and
makes it impossible for an undo to miss a field.  Edits of the same parameter in quick
succession (dragging a slider) merge into one step.
"""

from __future__ import annotations

import copy
import time
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtGui import QUndoCommand

from moshpit_menagerie.core.recipe import Step

MERGE_WINDOW_S = 1.5  # edits of one parameter further apart than this stay separate steps


@dataclass(frozen=True)
class RecipeState:
    """Everything an undo has to bring back."""

    steps: tuple[tuple[str, str], ...] = ()  # (mode, repr of params): for cheap equality
    seed: int = 0
    codec: str = "h264"
    quality: int = 20
    source: str | None = None
    selected: int = -1
    payload: tuple[Step, ...] = field(default=(), compare=False)  # deep copies, for restoring

    @staticmethod
    def capture(
        steps: list[Step], seed: int, codec: str, quality: int, source: str | None, selected: int
    ) -> RecipeState:
        copies = tuple(Step(s.mode, copy.deepcopy(s.params)) for s in steps)
        keys = tuple((s.mode, repr(sorted(s.params.items()))) for s in copies)
        return RecipeState(keys, seed, codec, quality, source, selected, copies)

    def same_content(self, other: RecipeState) -> bool:
        """Equal recipe (steps, seed, codec, quality, clip), ignoring which row is selected."""
        return (self.steps, self.seed, self.codec, self.quality, self.source) == (
            other.steps,
            other.seed,
            other.codec,
            other.quality,
            other.source,
        )

    def restored_steps(self) -> list[Step]:
        """Fresh deep copies of the saved steps (the stack keeps its own untouched)."""
        return [Step(s.mode, copy.deepcopy(s.params)) for s in self.payload]


def changed_keys(before: RecipeState, after: RecipeState) -> set[str]:
    """Names of the parameters (as ``"<row>:<name>"``) or settings that differ.

    Used to decide whether an edit may merge with the previous one: it must change exactly one
    thing.  A change in the number or order of steps returns ``{"structure"}``.
    """
    if len(before.payload) != len(after.payload) or [s.mode for s in before.payload] != [
        s.mode for s in after.payload
    ]:
        return {"structure"}
    keys: set[str] = set()
    for row, (old, new) in enumerate(zip(before.payload, after.payload, strict=True)):
        for name in old.params.keys() | new.params.keys():
            if old.params.get(name) != new.params.get(name):
                keys.add(f"{row}:{name}")
    for name in ("seed", "codec", "quality", "source"):
        if getattr(before, name) != getattr(after, name):
            keys.add(name)
    return keys


class StateCommand(QUndoCommand):
    """Swap the recipe between two snapshots.  ``apply`` puts a snapshot into the window."""

    def __init__(
        self,
        text: str,
        before: RecipeState,
        after: RecipeState,
        apply: Callable[[RecipeState], None],
        merge_key: str | None = None,
    ) -> None:
        super().__init__(text)
        self.before, self.after, self._apply = before, after, apply
        self.merge_key = merge_key
        self._pushed = False  # the first redo() is the edit that already happened
        self._when = time.monotonic()

    def redo(self) -> None:
        if not self._pushed:
            self._pushed = True
            return
        self._apply(self.after)

    def undo(self) -> None:
        self._apply(self.before)

    def id(self) -> int:  # noqa: A003 - Qt API name
        """Commands with the same id may merge (see :meth:`mergeWith`); -1 = never."""
        if self.merge_key is None:
            return -1
        return zlib.crc32(self.merge_key.encode()) & 0x7FFFFFFF

    def mergeWith(self, other: QUndoCommand) -> bool:  # noqa: N802 (Qt API)
        if not isinstance(other, StateCommand) or other.merge_key != self.merge_key:
            return False
        if other._when - self._when > MERGE_WINDOW_S:
            return False
        self.after = other.after
        self._when = other._when
        self.setText(other.text())
        return True


def describe(state: RecipeState) -> dict[str, Any]:
    """A readable summary (for tests and logs)."""
    return {"steps": [s.mode for s in state.payload], "seed": state.seed, "source": state.source}
