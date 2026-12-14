"""splice_swap: interleave P-frames from another clip.

What it looks like
    Two clips' motions fight: A's picture is pulled sometimes by its own movement,
    sometimes by B's, flickering between the two.

Why it happens
    Like ``cross_mosh`` but per frame: each P-frame of A is replaced by one of B's
    with probability ``p_mix``.  Both clips are normalized to the same size.

Parameters
    clip_b  The clip supplying replacement P-frames.
    p_mix   Probability a P-frame is replaced (0 = A only, 1 = B's motion only).
    offset  Starting P-frame in B.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from moshpit_menagerie.bitstream.m4v import Frame, FrameType
from moshpit_menagerie.modes.base import (
    Doc,
    FilePath,
    FrameMode,
    ModeContext,
    ModeParams,
    Range,
    register,
)
from moshpit_menagerie.modes.classic._util import MAX_FRAMES, replacement_frame
from moshpit_menagerie.modes.classic.cross_mosh import b_p_frames


@dataclass(frozen=True)
class SpliceSwapParams(ModeParams):
    clip_b: Annotated[str, FilePath(), Doc("Clip supplying replacement P-frames.")] = ""
    p_mix: Annotated[float, Range(0.0, 1.0), Doc("Probability a P-frame is swapped for B's.")] = 0.3
    offset: Annotated[int, Range(0, MAX_FRAMES), Doc("P-frames of B to skip first.")] = 0


@register
class SpliceSwap(FrameMode):
    name = "splice_swap"
    category = "classic"
    Params = SpliceSwapParams

    def transform(self, segment: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        assert isinstance(params, SpliceSwapParams)
        donors = b_p_frames(params.clip_b, ctx, self.name)
        out: list[Frame] = []
        p_index = 0
        for frame in segment:
            if frame.type != FrameType.P:
                out.append(frame)
                continue
            swap = ctx.rng.random() < params.p_mix  # always drawn: stable RNG stream
            donor = donors[(params.offset + p_index) % len(donors)]
            out.append(replacement_frame(frame, donor) if swap else frame)
            p_index += 1
        return out
