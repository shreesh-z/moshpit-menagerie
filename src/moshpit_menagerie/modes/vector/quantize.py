"""quantize: snap the direction of every vector to one of N angles.

What it looks like
    Motion becomes blocky and mechanical: with 4 directions everything moves like a
    pixel-art sprite (up/down/left/right only); with 8, like an old arcade game.

Why it happens
    Each vector keeps its length but its angle is rounded to the nearest of ``n_dirs``
    evenly spaced directions, so smooth, curved motion turns into straight staircase
    paths.

Parameters
    n_dirs     Number of allowed directions (4 = axis-aligned, 8 = plus diagonals).
    mag_step   Also round the length to a multiple of this many pixels (0 = keep length).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import numpy as np

from moshpit_menagerie.modes.base import Doc, ModeParams, Range, register
from moshpit_menagerie.modes.vector.base import HALF_PEL, MV, State, VectorMode


@dataclass(frozen=True)
class QuantizeParams(ModeParams):
    n_dirs: Annotated[int, Range(2, 32), Doc("Number of allowed directions.")] = 8
    mag_step: Annotated[
        float, Range(0.0, 32.0), Doc("Round length to multiples of this (px); 0 = off.")
    ] = 0.0


@register
class Quantize(VectorMode):
    name = "quantize"
    Params = QuantizeParams

    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        assert isinstance(params, QuantizeParams)
        length = np.hypot(mv[..., 0], mv[..., 1])
        angle = np.arctan2(mv[..., 1], mv[..., 0])
        step = 2 * np.pi / params.n_dirs
        snapped = np.round(angle / step) * step
        if params.mag_step > 0:
            unit = params.mag_step * HALF_PEL
            length = np.round(length / unit) * unit
        return np.stack([length * np.cos(snapped), length * np.sin(snapped)], axis=-1).astype(
            np.float32
        )
