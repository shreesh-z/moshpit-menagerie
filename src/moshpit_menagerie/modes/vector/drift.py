"""drift: add a constant vector to every macroblock (a forced pan).

What it looks like
    The whole picture slowly slides in one direction while the original motion still
    happens on top, as if the camera were being dragged.

Why it happens
    Adding the same offset to each vector makes every block copy from a spot further
    along; because P-frames reference the already-shifted picture, the offset compounds.

Parameters
    dx, dy  Pixels per frame to add (positive x: content comes from the right).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import numpy as np

from moshpit_menagerie.modes.base import Doc, ModeParams, Range, register
from moshpit_menagerie.modes.vector.base import HALF_PEL, MV, State, VectorMode


@dataclass(frozen=True)
class DriftParams(ModeParams):
    dx: Annotated[float, Range(-64.0, 64.0), Doc("Horizontal drift, pixels per frame.")] = 2.0
    dy: Annotated[float, Range(-64.0, 64.0), Doc("Vertical drift, pixels per frame.")] = 0.0


@register
class Drift(VectorMode):
    name = "drift"
    Params = DriftParams

    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        assert isinstance(params, DriftParams)
        return mv + np.array([params.dx, params.dy], dtype=np.float32) * HALF_PEL
