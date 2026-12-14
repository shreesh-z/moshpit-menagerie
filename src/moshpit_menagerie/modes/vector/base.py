"""Vector modes: pure per-frame functions on motion vectors.

Signature
---------
``frame(mv, t, rng, params, state) -> mv``

* ``mv``     float32 ``[rows, cols, 2]``, ``(dx, dy)`` per macroblock in **half-pel** units
* ``t``      frame number in the stream
* ``rng``    the job's one seeded ``numpy.random.Generator``
* ``params`` the mode's frozen params dataclass
* ``state``  a dict owned by the caller, for modes with memory (smoothing, momentum).
  A stateless mode ignores it.  Everything a mode remembers lives there, never in globals.

There is no file I/O and no ffedit in these functions, so the same function can run inside
an ffedit script today and an fflive script in Phase 7.  Parameters are flat and
range-annotated, so each one has the address ``/moshpit-menagerie/<mode>/<param>``.

:class:`StepRunner` applies a list of steps to one frame; the ffedit script runtime and
the JSON backend both use it, which is why their results are identical.
"""

from __future__ import annotations

from abc import abstractmethod
from typing import Any

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.modes.base import Mode, ModeParams, get_mode
from moshpit_menagerie.mv.field import HALF_PEL, fcode_range, to_int16

MV = NDArray[np.float32]
State = dict[str, Any]

__all__ = ["HALF_PEL", "MV", "State", "StepRunner", "VectorMode", "grid_coords"]


class VectorMode(Mode):
    """A motion-vector mode (needs ffglitch's ``ffedit``)."""

    category = "vector"

    @abstractmethod
    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        """Return the new vectors for frame ``t``."""

    def idle(self, mv: MV, t: int, params: ModeParams, state: State) -> None:
        """Called instead of :meth:`frame` for frames outside the regions (default: nothing)."""


def grid_coords(rows: int, cols: int) -> tuple[NDArray[np.float32], NDArray[np.float32]]:
    """Macroblock-centre coordinates ``(x, y)``, each ``[rows, cols]``, in ``0..1``."""
    ys = (np.arange(rows, dtype=np.float32) + 0.5) / rows
    xs = (np.arange(cols, dtype=np.float32) + 0.5) / cols
    x, y = np.meshgrid(xs, ys)
    return x.astype(np.float32), y.astype(np.float32)


def get_vector_mode(name: str) -> VectorMode:
    """Look up ``name`` and make sure it is a vector mode."""
    mode = get_mode(name)
    if not isinstance(mode, VectorMode):
        raise TypeError(f"{name!r} is not a vector mode.")
    return mode


class StepRunner:
    """Apply a list of ``(mode name, params dict)`` steps to frames, one at a time."""

    def __init__(self, steps: list[dict[str, Any]], seed: int, fps: float) -> None:
        self.rng = np.random.default_rng(seed)
        self.fps = fps
        self.steps: list[tuple[VectorMode, ModeParams]] = []
        for step in steps:
            mode = get_vector_mode(step["mode"])
            self.steps.append((mode, mode.Params.from_dict(step.get("params", {}))))
        self.states: list[State] = [{} for _ in self.steps]

    def process(
        self, vectors: NDArray[np.int16], valid: NDArray[np.bool_], t: int, fcode: tuple[int, int]
    ) -> NDArray[np.int16]:
        """Run every step on frame ``t``; keep invalid macroblocks and clamp to the f_code range."""
        mv = vectors.astype(np.float32)
        for (mode, params), state in zip(self.steps, self.states, strict=True):
            if self._active(params, t):
                mv = mode.frame(mv, t, self.rng, params, state)
            else:
                mode.idle(mv, t, params, state)
        out = np.where(valid[..., None], mv, vectors)
        lo_x, hi_x = fcode_range(fcode[0])
        lo_y, hi_y = fcode_range(fcode[1])
        out[..., 0] = np.clip(out[..., 0], lo_x, hi_x)
        out[..., 1] = np.clip(out[..., 1], lo_y, hi_y)
        return to_int16(out)

    def _active(self, params: ModeParams, t: int) -> bool:
        if not params.regions:
            return True
        seconds = t / self.fps
        return any(start <= seconds < end for start, end in params.regions)
