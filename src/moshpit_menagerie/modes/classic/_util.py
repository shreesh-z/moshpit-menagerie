"""Small helpers shared by the classic modes."""

from __future__ import annotations

from collections.abc import Callable

from moshpit_menagerie.bitstream.m4v import Frame, FrameType

MAX_FRAMES = (
    1500  # upper end of frame-count ranges: about a minute at 25 fps (keeps dice/mutants useful)
)


def p_positions(segment: list[Frame]) -> list[int]:
    """Positions (within ``segment``) of all P-frames."""
    return [i for i, f in enumerate(segment) if f.type == FrameType.P]


def chunks(items: list[int], size: int) -> list[list[int]]:
    """Split ``items`` into consecutive chunks of ``size`` (one chunk if ``size`` <= 0)."""
    if size <= 0:
        return [items]
    return [items[i : i + size] for i in range(0, len(items), size)]


def reorder_p_frames(
    segment: list[Frame], window: int, order: Callable[[int], list[int]]
) -> list[Frame]:
    """Rearrange P-frames inside windows of ``window`` P-frames; I-frames never move.

    ``order(n)`` returns a permutation of ``range(n)``: output slot ``j`` of a
    window receives the window's ``order(n)[j]``-th P-frame.
    """
    out = list(segment)
    for chunk in chunks(p_positions(segment), window):
        for slot, source in zip(chunk, order(len(chunk)), strict=True):
            out[slot] = segment[chunk[source]]
    return out


def replacement_frame(original: Frame, donor: Frame) -> Frame:
    """``donor``'s bytes in ``original``'s timeline slot."""
    return Frame(original.index, donor.type, donor.data)
