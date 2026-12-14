"""hold_and_bleed: freeze the picture, then release a burst of repeated motion.

What it looks like
    The image sits still (the world pauses), then lurches: colour smears in one
    direction as if everything that was held back leaks out at once.

Why it happens
    Dropping P-frames removes motion the decoder would have applied, so the picture
    holds.  The next P-frame still describes "where things are relative to the
    frame you skipped", and repeating it applies that large jump several times.

Parameters
    hold_len   P-frames dropped (the freeze).
    burst_len  Times the next P-frame is played (the bleed).
    play_len   Normal frames between cycles.
    cycles     How many hold+burst cycles (0 = repeat to the end of the region).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from moshpit_menagerie.bitstream.m4v import Frame, FrameType
from moshpit_menagerie.modes.base import Doc, FrameMode, ModeContext, ModeParams, Range, register


@dataclass(frozen=True)
class HoldAndBleedParams(ModeParams):
    hold_len: Annotated[
        int, Range(1, 300), Doc("P-frames to drop (freeze duration in frames).")
    ] = 15
    burst_len: Annotated[int, Range(1, 300), Doc("How many times the next P-frame is played.")] = 20
    play_len: Annotated[int, Range(0, 600), Doc("Normal frames between cycles.")] = 30
    cycles: Annotated[
        int, Range(0, 100), Doc("Number of cycles; 0 repeats until the region ends.")
    ] = 1


@register
class HoldAndBleed(FrameMode):
    name = "hold_and_bleed"
    category = "classic"
    Params = HoldAndBleedParams

    def transform(self, segment: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        assert isinstance(params, HoldAndBleedParams)
        out: list[Frame] = []
        pos = 0
        done = 0
        while pos < len(segment) and (params.cycles == 0 or done < params.cycles):
            # keep any leading I-frame: the decoder needs it
            while pos < len(segment) and segment[pos].type != FrameType.P:
                out.append(segment[pos])
                pos += 1
            # hold: drop up to hold_len P-frames, never an I-frame
            dropped = 0
            while pos < len(segment) and dropped < params.hold_len:
                if segment[pos].type == FrameType.P:
                    dropped += 1
                else:
                    out.append(segment[pos])
                pos += 1
            # bleed: play the next P-frame burst_len times
            if pos < len(segment):
                out += [segment[pos]] * params.burst_len
                pos += 1
            # play normally before the next cycle
            out += segment[pos : pos + params.play_len]
            pos += params.play_len
            done += 1
        return out + segment[pos:]
