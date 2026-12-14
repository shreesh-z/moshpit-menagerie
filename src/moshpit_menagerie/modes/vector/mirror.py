"""mirror: reflect the motion field so the picture moves symmetrically (kaleidoscope).

What it looks like
    Motion on one side of the frame is copied, mirrored, onto the other: the image
    breathes and tears in symmetric patterns.

Why it happens
    The vectors of one half are copied to the other half in mirrored positions.  A
    reflected movement also has its component across the mirror flipped, otherwise the
    copy would not look like a reflection.

Parameters
    symmetry      ``lr`` (left/right), ``tb`` (top/bottom) or ``quad`` (both).
    use_second    Copy from the right/bottom half instead of the left/top half.
    flip_vectors  Flip the component across the mirror (true reflection).  Off gives
                  "translated" symmetry, which tears more.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import numpy as np

from moshpit_menagerie.modes.base import Choice, Doc, ModeParams, register
from moshpit_menagerie.modes.vector.base import MV, State, VectorMode


@dataclass(frozen=True)
class MirrorParams(ModeParams):
    symmetry: Annotated[str, Choice(("lr", "tb", "quad")), Doc("Mirror axes.")] = "lr"
    use_second: Annotated[bool, Doc("Take the source half from the right/bottom.")] = False
    flip_vectors: Annotated[bool, Doc("Flip the vector component across the mirror.")] = True


def mirror_axis(mv: MV, axis: int, component: int, use_second: bool, flip: bool) -> MV:
    """Make ``mv`` symmetric along ``axis`` (0 = top/bottom, 1 = left/right).

    The source half is copied, mirrored, onto the other half; ``component`` is the
    vector component that points across the mirror.
    """
    work = np.flip(mv, axis) if use_second else mv  # the source half is now the first half
    n = work.shape[axis]
    mirrored = np.flip(work, axis).copy()
    if flip:
        mirrored[..., component] *= -1
    index: list[slice] = [slice(None)] * work.ndim
    index[axis] = slice(n - n // 2, n)  # the destination half
    out = work.copy()
    out[tuple(index)] = mirrored[tuple(index)]
    return np.flip(out, axis).copy() if use_second else out


@register
class Mirror(VectorMode):
    name = "mirror"
    Params = MirrorParams

    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        assert isinstance(params, MirrorParams)
        out = mv
        if params.symmetry in ("lr", "quad"):
            out = mirror_axis(out, 1, 0, params.use_second, params.flip_vectors)
        if params.symmetry in ("tb", "quad"):
            out = mirror_axis(out, 0, 1, params.use_second, params.flip_vectors)
        return out
