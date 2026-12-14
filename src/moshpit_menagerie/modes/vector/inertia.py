"""inertia: motion carries momentum, so the picture keeps coasting.

What it looks like
    Movement lags behind the action and overshoots: things start moving late and keep
    sliding after they should have stopped.

Why it happens
    The new vector is ``v_t = beta * v_(t-1) + (1 - beta) * v_t``: mostly what we did last
    frame, with only a little of what the video actually does now.

Parameters
    beta  Momentum.  0 = unchanged; close to 1 = the picture barely reacts to new motion.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import numpy as np

from moshpit_menagerie.modes.base import Doc, ModeParams, Range, register
from moshpit_menagerie.modes.vector.base import MV, State, VectorMode


@dataclass(frozen=True)
class InertiaParams(ModeParams):
    beta: Annotated[
        float, Range(0.0, 0.99), Doc("Momentum: share of the previous output kept.")
    ] = 0.9


@register
class Inertia(VectorMode):
    name = "inertia"
    Params = InertiaParams

    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        assert isinstance(params, InertiaParams)
        prev = state.get("v", mv)
        out: MV = (params.beta * prev + (1.0 - params.beta) * mv).astype(np.float32)
        state["v"] = out
        return out

    def idle(self, mv: MV, t: int, params: ModeParams, state: State) -> None:
        state.clear()
