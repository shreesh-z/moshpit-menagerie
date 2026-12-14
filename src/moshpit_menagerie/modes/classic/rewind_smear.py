"""rewind_smear: play P-frames in reverse order.

What it looks like
    Motion runs backwards while the picture degrades: a rewinding, smearing wash
    where things retrace their path but leave trails.

Why it happens
    P-frames are differences.  Applying a sequence of differences in reverse order
    does not undo them (they were computed against a different picture each time),
    so the movement reverses but the colours and edges drift.

Parameters
    chunk  Reverse every ``chunk`` P-frames separately (0 = reverse the whole region
           at once).  Small chunks give short rewinding stutters.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from moshpit_menagerie.bitstream.m4v import Frame
from moshpit_menagerie.modes.base import Doc, FrameMode, ModeContext, ModeParams, Range, register
from moshpit_menagerie.modes.classic._util import reorder_p_frames


@dataclass(frozen=True)
class RewindSmearParams(ModeParams):
    chunk: Annotated[
        int, Range(0, 600), Doc("Reverse in chunks of N P-frames (0 = whole region).")
    ] = 0


@register
class RewindSmear(FrameMode):
    name = "rewind_smear"
    category = "classic"
    Params = RewindSmearParams

    def transform(self, segment: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        assert isinstance(params, RewindSmearParams)
        return reorder_p_frames(segment, params.chunk, lambda n: list(range(n - 1, -1, -1)))
