"""viscous: average the motion over time so it behaves like a thick fluid.

What it looks like
    Sharp movements are smeared out into slow, syrupy flows; the picture keeps moving
    for a while after the original motion stopped.

Why it happens
    Each frame's vectors are replaced by the average of the last few frames' vectors, so
    blocks keep being dragged along old motion.

Parameters
    kind    ``window``: plain average of the last ``window`` frames.
            ``ema``: exponential average, ``alpha`` = how much of the past is kept.
    window  Number of frames averaged (``window`` kind).
    alpha   Weight of the past (``ema`` kind); 0 = no smoothing, near 1 = very thick.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Annotated

import numpy as np

from moshpit_menagerie.modes.base import Choice, Doc, ModeParams, Range, register
from moshpit_menagerie.modes.vector.base import MV, State, VectorMode


@dataclass(frozen=True)
class ViscousParams(ModeParams):
    kind: Annotated[str, Choice(("window", "ema")), Doc("Averaging method.")] = "window"
    window: Annotated[int, Range(1, 120), Doc("Frames in the moving average.")] = 8
    alpha: Annotated[float, Range(0.0, 0.99), Doc("Weight of the past for the EMA.")] = 0.8


@register
class Viscous(VectorMode):
    name = "viscous"
    Params = ViscousParams

    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        assert isinstance(params, ViscousParams)
        if params.kind == "ema":
            prev = state.get("ema", mv)
            out: MV = (params.alpha * prev + (1.0 - params.alpha) * mv).astype(np.float32)
            state["ema"] = out
            return out
        history: deque[MV] = state.setdefault("history", deque(maxlen=params.window))
        history.append(mv)
        return np.mean(history, axis=0, dtype=np.float32)

    def idle(self, mv: MV, t: int, params: ModeParams, state: State) -> None:
        state.clear()  # smoothing restarts when the region begins
