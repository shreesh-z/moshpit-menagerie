"""vortex: add an analytic flow field (whirlpool, fountain, saddle, dipole).

What it looks like
    The picture swirls around a point, or streams out of / into it, as if stirred.  The
    whole clip's own motion still plays on top.

Why it happens
    A vector field is added to every macroblock's vector.  The decoder then drags pixels
    along these streamlines every frame, so the shape of the field gets painted onto the
    picture and builds up over time.

Parameters
    type      ``rotation`` (whirlpool), ``source`` (fountain), ``sink`` (drain),
              ``saddle`` (hyperbolic stretch), ``dipole`` (source and sink pair).
    cx, cy    Centre, as a fraction of the frame (0..1).
    strength  Peak speed in pixels per frame (negative reverses the direction).
    falloff   How fast it fades with distance (0 = constant magnitude everywhere).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import numpy as np

from moshpit_menagerie.modes.base import Choice, Doc, ModeParams, Range, register
from moshpit_menagerie.modes.vector.base import HALF_PEL, MV, State, VectorMode, grid_coords

TYPES = ("rotation", "source", "sink", "saddle", "dipole")


@dataclass(frozen=True)
class VortexParams(ModeParams):
    type: Annotated[str, Choice(TYPES), Doc("Shape of the added field.")] = "rotation"
    cx: Annotated[float, Range(0.0, 1.0), Doc("Centre x (fraction of width).")] = 0.5
    cy: Annotated[float, Range(0.0, 1.0), Doc("Centre y (fraction of height).")] = 0.5
    strength: Annotated[float, Range(-32.0, 32.0), Doc("Peak speed, pixels per frame.")] = 4.0
    falloff: Annotated[float, Range(0.0, 10.0), Doc("Fade with distance; 0 = none.")] = 1.5


def field(params: VortexParams, rows: int, cols: int) -> MV:
    """The analytic field ``[rows, cols, 2]`` in half-pel units."""
    x, y = grid_coords(rows, cols)
    aspect = cols / rows  # keep circles round on wide frames
    if params.type == "dipole":
        half_sep = 0.15
        a = _radial(x - (params.cx + half_sep), y - params.cy, aspect, params.falloff)
        b = _radial(x - (params.cx - half_sep), y - params.cy, aspect, params.falloff)
        vec = a - b  # source on the right, sink on the left
    else:
        dx, dy = (x - params.cx) * aspect, y - params.cy
        r = np.sqrt(dx * dx + dy * dy) + 1e-6
        unit = np.stack([dx / r, dy / r], axis=-1)
        decay = np.exp(-params.falloff * r)[..., None]
        if params.type == "rotation":
            vec = np.stack([-unit[..., 1], unit[..., 0]], axis=-1) * decay
        elif params.type == "source":
            vec = unit * decay
        elif params.type == "sink":
            vec = -unit * decay
        else:  # saddle: stretch along x, squeeze along y
            vec = np.stack([unit[..., 0], -unit[..., 1]], axis=-1) * decay
    return np.asarray(vec * params.strength * HALF_PEL, dtype=np.float32)


def _radial(dx: MV, dy: MV, aspect: float, falloff: float) -> MV:
    dx = dx * aspect
    r = np.sqrt(dx * dx + dy * dy) + 1e-6
    unit = np.stack([dx / r, dy / r], axis=-1) * np.exp(-falloff * r)[..., None]
    return np.asarray(unit, dtype=np.float32)


@register
class Vortex(VectorMode):
    name = "vortex"
    Params = VortexParams

    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        assert isinstance(params, VortexParams)
        if "field" not in state or state["field"].shape != mv.shape:
            state["field"] = field(params, mv.shape[0], mv.shape[1])  # same every frame: cache
        return np.asarray(mv + state["field"], dtype=np.float32)
