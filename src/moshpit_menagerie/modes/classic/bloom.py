"""bloom: repeat one P-frame so its motion compounds into a growing pixel bloom.

What it looks like
    A moment of movement keeps happening: colours swell outwards (or along the
    motion direction) and the picture appears to inflate or pour.

Why it happens
    A P-frame says "shift these macroblocks by (dx, dy)".  Decoded once, the shift
    is one step.  Duplicate the frame N times and the same shift is applied N times
    to already-shifted pixels, so the displacement adds up.

Parameters
    frame_index  Which P-frame to repeat, counted from the start of the region.
    repeats      How many extra copies to insert.
    spacing      1 = copies back to back; k = copies separated by k-1 normal frames
                 (a slower, stuttering bloom).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from moshpit_menagerie.bitstream.m4v import Frame
from moshpit_menagerie.modes.base import Doc, FrameMode, ModeContext, ModeParams, Range, register
from moshpit_menagerie.modes.classic._util import MAX_FRAMES, p_positions


@dataclass(frozen=True)
class BloomParams(ModeParams):
    frame_index: Annotated[
        int,
        Range(0, MAX_FRAMES),
        Doc("Frame (from region start) at or after which the first P-frame is repeated."),
    ] = 10
    repeats: Annotated[int, Range(1, 500), Doc("Number of extra copies of the P-frame.")] = 30
    spacing: Annotated[int, Range(1, 60), Doc("Frames between copies (1 = back to back).")] = 1


@register
class Bloom(FrameMode):
    name = "bloom"
    category = "classic"
    Params = BloomParams

    def transform(self, segment: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        assert isinstance(params, BloomParams)
        candidates = [i for i in p_positions(segment) if i >= params.frame_index]
        if not candidates:
            return segment
        target = candidates[0]
        out = segment[: target + 1]
        rest = segment[target + 1 :]
        for _ in range(params.repeats):
            out.append(segment[target])
            # let `spacing - 1` original frames play between copies
            out += rest[: params.spacing - 1]
            rest = rest[params.spacing - 1 :]
        return out + rest
