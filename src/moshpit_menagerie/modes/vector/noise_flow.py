"""noise_flow: add curl noise, a smooth flow that never bunches up or thins out.

What it looks like
    The picture ripples and eddies like ink in water; nothing explodes or collapses, it
    just churns.

Why it happens
    The added vectors are the *curl* of a smooth random scalar field (a sum of travelling
    sine waves), which makes the flow divergence-free, so pixels are swirled around
    rather than pushed together or apart.

Parameters
    scale      Size of the eddies as a number of waves across the frame (small = big swirls).
    speed      How fast the pattern evolves (radians per frame).
    amplitude  Peak speed in pixels per frame.
    octaves    Layers of detail.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.modes.base import Doc, ModeParams, Range, register
from moshpit_menagerie.modes.vector.base import HALF_PEL, MV, State, VectorMode, grid_coords


@dataclass(frozen=True)
class NoiseFlowParams(ModeParams):
    scale: Annotated[
        float, Range(0.5, 12.0), Doc("Waves across the frame (small = big swirls).")
    ] = 2.5
    speed: Annotated[float, Range(0.0, 1.0), Doc("Evolution speed, radians per frame.")] = 0.08
    amplitude: Annotated[float, Range(0.0, 32.0), Doc("Peak speed, pixels per frame.")] = 4.0
    octaves: Annotated[int, Range(1, 4), Doc("Layers of detail.")] = 2


@register
class NoiseFlow(VectorMode):
    name = "noise_flow"
    Params = NoiseFlowParams

    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        assert isinstance(params, NoiseFlowParams)
        if "waves" not in state:  # drawn once, on the first frame, from the job's rng
            n = params.octaves * 3
            state["waves"] = rng.uniform(
                0, 2 * np.pi, size=(n, 3)
            )  # direction, phase, speed jitter
        flow = self.curl(params, state["waves"], t, mv.shape[0], mv.shape[1])
        return np.asarray(mv + flow, dtype=np.float32)

    @staticmethod
    def curl(
        params: NoiseFlowParams, waves: NDArray[np.float64], t: int, rows: int, cols: int
    ) -> MV:
        """Curl of ``psi = sum a_k sin(k . p + w_k t + phase_k)``, evaluated analytically."""
        x, y = grid_coords(rows, cols)
        aspect = cols / rows
        px, py = x * aspect, y  # keep eddies round
        vx = np.zeros_like(px)
        vy = np.zeros_like(px)
        for i, (direction, phase, jitter) in enumerate(waves):
            octave = i // 3
            k = 2 * np.pi * params.scale * (2**octave)
            kx, ky = k * np.cos(direction), k * np.sin(direction)
            amp = 1.0 / (2**octave) / k  # so peak velocity does not grow with frequency
            arg = kx * px + ky * py + params.speed * (0.5 + jitter / (2 * np.pi)) * t + phase
            d_psi = amp * np.cos(arg)  # derivative of sin(arg) w.r.t. arg
            vx += ky * d_psi  # curl: (dpsi/dy, -dpsi/dx)
            vy -= kx * d_psi
        field = np.stack([vx, vy], axis=-1)
        peak = float(np.abs(field).max()) or 1.0
        return (field / peak * params.amplitude * HALF_PEL).astype(np.float32)
