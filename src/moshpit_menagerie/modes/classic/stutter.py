"""stutter: shuffle P-frames inside small windows.

What it looks like
    Motion jitters back and forth: things step forward, snap back, repeat.  The
    overall scene still travels forward, but every movement is nervous.

Why it happens
    Each P-frame moves blocks relative to the previous decoded picture.  Swapping
    two neighbours applies their displacements in the wrong order, so the picture
    overshoots and recovers (or fails to recover).

Parameters
    window     Number of consecutive P-frames shuffled together.
    swap_prob  Chance that a window gets shuffled (0 = never, 1 = every window).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from moshpit_menagerie.bitstream.m4v import Frame
from moshpit_menagerie.modes.base import Doc, FrameMode, ModeContext, ModeParams, Range, register
from moshpit_menagerie.modes.classic._util import chunks, p_positions


@dataclass(frozen=True)
class StutterParams(ModeParams):
    window: Annotated[int, Range(2, 120), Doc("P-frames per shuffle window.")] = 6
    swap_prob: Annotated[float, Range(0.0, 1.0), Doc("Probability that a window is shuffled.")] = (
        0.6
    )


@register
class Stutter(FrameMode):
    name = "stutter"
    category = "classic"
    Params = StutterParams

    def transform(self, segment: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        assert isinstance(params, StutterParams)
        out = list(segment)
        for chunk in chunks(p_positions(segment), params.window):
            shuffled = ctx.rng.random() < params.swap_prob  # always drawn: stable RNG stream
            order = ctx.rng.permutation(len(chunk))
            if shuffled:
                for slot, source in zip(chunk, order, strict=True):
                    out[slot] = segment[chunk[int(source)]]
        return out
