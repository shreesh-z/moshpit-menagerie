"""cross_mosh: clip A's picture moved by clip B's motion.

What it looks like
    A's image keeps its colours and shapes but starts to move like B: A's face
    dances to B's camera pan.

Why it happens
    A's I-frame supplies the pixels.  B's P-frames only contain motion (and small
    corrections), so decoding A's I-frame followed by B's P-frames drags A's pixels
    along B's motion.  Both clips are normalized to the same size so macroblock
    grids line up.

Parameters
    clip_b  The clip providing the motion.
    offset  Skip this many of B's P-frames before starting.
    length  Number of A's P-frames to replace (0 = to the end of the region).
            If B runs out of P-frames it loops.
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
    ParamError,
    Range,
    register,
)
from moshpit_menagerie.modes.classic._util import MAX_FRAMES, replacement_frame


@dataclass(frozen=True)
class CrossMoshParams(ModeParams):
    clip_b: Annotated[str, FilePath(), Doc("Clip whose motion (P-frames) is used.")] = ""
    offset: Annotated[int, Range(0, MAX_FRAMES), Doc("P-frames of B to skip first.")] = 0
    length: Annotated[
        int, Range(0, MAX_FRAMES), Doc("P-frames of A to replace (0 = all in region).")
    ] = 0


def b_p_frames(clip_b: str, ctx: ModeContext, mode: str) -> list[Frame]:
    """All P-frames of clip B (error if it is unset or has none)."""
    if not clip_b:
        raise ParamError(f"{mode} needs clip_b=PATH (the second clip). Add --param clip_b=PATH.")
    frames = [f for f in ctx.load_clip(clip_b) if f.type == FrameType.P]
    if not frames:
        raise ParamError(f"{clip_b} has no P-frames to borrow. Is it longer than one frame?")
    return frames


@register
class CrossMosh(FrameMode):
    name = "cross_mosh"
    category = "classic"
    Params = CrossMoshParams

    def transform(self, segment: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        assert isinstance(params, CrossMoshParams)
        donors = b_p_frames(params.clip_b, ctx, self.name)
        out: list[Frame] = []
        replaced = 0
        for frame in segment:
            limit_hit = params.length and replaced >= params.length
            if frame.type != FrameType.P or limit_hit:
                out.append(frame)
                continue
            donor = donors[(params.offset + replaced) % len(donors)]
            out.append(replacement_frame(frame, donor))
            replaced += 1
        return out
