"""pulse: rhythmic P-frame repetition on a BPM grid.

What it looks like
    The picture throbs in time: on every beat, motion surges and smears, then
    settles until the next beat.  With swing, every other pulse arrives late.

Why it happens
    Same mechanism as ``bloom`` (a repeated P-frame compounds its motion) but
    triggered on a musical grid.  There is no audio input; audio is dropped
    throughout this project, so the grid comes from ``bpm`` alone.

Parameters
    bpm       Beats per minute.
    division  Pulses per beat (2 = eighth notes).
    swing     Delay of every second pulse as a fraction of the pulse length
              (0 = straight, 0.5 ~ triplet feel).
    depth     Extra copies of the frame on each pulse.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from moshpit_menagerie.bitstream.m4v import Frame, FrameType
from moshpit_menagerie.modes.base import Doc, FrameMode, ModeContext, ModeParams, Range, register


@dataclass(frozen=True)
class PulseParams(ModeParams):
    bpm: Annotated[float, Range(20.0, 300.0), Doc("Tempo in beats per minute.")] = 120.0
    division: Annotated[int, Range(1, 8), Doc("Pulses per beat.")] = 1
    swing: Annotated[
        float, Range(0.0, 0.66), Doc("Delay of every second pulse (fraction of a pulse).")
    ] = 0.0
    depth: Annotated[int, Range(1, 30), Doc("Extra copies of the P-frame per pulse.")] = 4


def pulse_offsets(n_frames: int, fps: float, params: PulseParams) -> set[int]:
    """Frame offsets (relative to the segment start) where a pulse lands."""
    step = 60.0 / params.bpm / params.division  # seconds per pulse
    offsets: set[int] = set()
    k = 0
    while True:
        t = k * step + (params.swing * step if k % 2 else 0.0)
        offset = round(t * fps)
        if offset >= n_frames:
            break
        if offset > 0:  # frame 0 is the I-frame
            offsets.add(offset)
        k += 1
    return offsets


@register
class Pulse(FrameMode):
    name = "pulse"
    category = "classic"
    Params = PulseParams

    def transform(self, segment: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        assert isinstance(params, PulseParams)
        hits = pulse_offsets(len(segment), ctx.fps, params)
        out: list[Frame] = []
        for i, frame in enumerate(segment):
            out.append(frame)
            if i in hits and frame.type == FrameType.P:
                out += [frame] * params.depth
        return out
