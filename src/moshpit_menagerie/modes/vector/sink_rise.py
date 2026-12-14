"""sink_rise: scale one component of every vector (sink = shrink, rise = amplify).

What it looks like
    ``scale=0`` on y: all vertical motion is killed, things can only slide sideways (the
    picture "sinks" into horizontal streaks).  ``scale`` above 1: motion is exaggerated
    and the picture "rises" and tears.  Negative: motion reverses.

Why it happens
    Each macroblock copies pixels from where its vector points.  Changing the vector
    changes where it copies from, and since the following P-frames build on the result, the
    error accumulates instead of washing out.

Parameters
    axis   Which component to scale: ``x``, ``y`` or ``both``.
    scale  Multiplier (0 = remove that motion, 1 = unchanged, >1 = exaggerate, <0 = reverse).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import numpy as np

from moshpit_menagerie.modes.base import Choice, Doc, ModeParams, Range, register
from moshpit_menagerie.modes.vector.base import MV, State, VectorMode


@dataclass(frozen=True)
class SinkRiseParams(ModeParams):
    axis: Annotated[str, Choice(("x", "y", "both")), Doc("Component(s) to scale.")] = "y"
    scale: Annotated[
        float, Range(-3.0, 6.0), Doc("0 removes motion, >1 exaggerates, <0 reverses.")
    ] = 0.0


@register
class SinkRise(VectorMode):
    name = "sink_rise"
    Params = SinkRiseParams

    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        assert isinstance(params, SinkRiseParams)
        out = mv.copy()
        if params.axis in ("x", "both"):
            out[..., 0] *= params.scale
        if params.axis in ("y", "both"):
            out[..., 1] *= params.scale
        return out
