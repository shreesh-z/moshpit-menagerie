"""melt: remove I-frames so motion keeps smearing the old picture.

What it looks like
    The image stops refreshing.  Colours and shapes slide, stretch and drip along
    the motion of whatever comes next, like wax melting down the frame.

Why it happens
    An I-frame is a full picture; P-frames only store "move these blocks, add this
    small correction".  Delete an I-frame and the decoder keeps applying the next
    P-frames' motion to the *previous* picture.  The corrections no longer match
    what they were computed against, so errors accumulate instead of resetting.

    A normalized clip normally has a single I-frame (nothing to remove), so this
    mode asks for one every ``gop`` frames and then deletes them all.

Parameters
    gop           How often the normalizer places an I-frame before they're removed.
                  Smaller = more frequent "would-be refreshes" that get swallowed.
    keep_first_i  Keep the very first I-frame (the decoder needs one to start).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from moshpit_menagerie.bitstream.m4v import Frame, FrameType
from moshpit_menagerie.modes.base import Doc, FrameMode, ModeContext, ModeParams, Range, register


@dataclass(frozen=True)
class MeltParams(ModeParams):
    gop: Annotated[
        int, Range(2, 1000), Doc("Normalize with an I-frame every N frames, then drop them.")
    ] = 24
    keep_first_i: Annotated[bool, Doc("Keep the first I-frame so decoding can start.")] = True


@register
class Melt(FrameMode):
    name = "melt"
    category = "classic"
    Params = MeltParams

    def gop(self, params: ModeParams) -> int | None:
        assert isinstance(params, MeltParams)
        return params.gop

    def transform(self, segment: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        assert isinstance(params, MeltParams)
        return [
            f for f in segment if f.type != FrameType.I or (params.keep_first_i and f.index == 0)
        ]
