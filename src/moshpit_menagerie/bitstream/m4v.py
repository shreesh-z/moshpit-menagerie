"""Split and join MPEG-4 Part 2 elementary streams (``.m4v``).

What it is
----------
A ``.m4v`` file is a header (VOS/VOL, maybe user data) followed by VOPs (video
object planes = frames).  Each VOP begins with the start code ``00 00 01 B6``;
the top two bits of the next byte are ``vop_coding_type``:
``00`` = I, ``01`` = P, ``10`` = B, ``11`` = S (sprite).

Why this is easy
----------------
MPEG-4 forbids ``00 00 01`` inside coded data, so a plain byte search for the VOP
start code finds every frame boundary with no decoding.  Frames are zero-copy
``memoryview`` slices of an ``mmap``.

Header blocks between frames
----------------------------
With a GOP, the encoder writes a user-data block (``00 00 01 B2 "Lavc..."``) and a
Group-of-VOPs header (``00 00 01 B3`` + 3 bytes) before each later I-VOP.  VOP data
contains no start codes, so a frame's own bytes end at the first start code after its
VOP header; everything from there to the next VOP start code is attached to the *next*
frame.  Dropping or copying a frame therefore moves its header blocks with it.

Joining ``header + frames`` reproduces the original file byte for byte.
"""

from __future__ import annotations

import mmap
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

VOP_START = b"\x00\x00\x01\xb6"
START_PREFIX = b"\x00\x00\x01"
GOV_START = b"\x00\x00\x01\xb3"
USER_DATA_START = b"\x00\x00\x01\xb2"


class M4vError(ValueError):
    """The file is not a usable MPEG-4 Part 2 elementary stream."""


class FrameType(IntEnum):
    """``vop_coding_type``."""

    I = 0  # noqa: E741
    P = 1
    B = 2
    S = 3


@dataclass(frozen=True, slots=True)
class Frame:
    """One VOP.  ``index`` is its position in the *original* stream."""

    index: int
    type: FrameType
    data: bytes | memoryview


@dataclass
class Stream:
    """A parsed stream: the header bytes plus its frames."""

    header: bytes
    frames: list[Frame]
    _mmap: mmap.mmap | None = None  # keeps the frame memoryviews valid

    def join(self, frames: list[Frame] | None = None) -> bytes:
        """Serialise the header and ``frames`` (default: the original frames)."""
        chosen = self.frames if frames is None else frames
        return join(self.header, chosen)


def read_stream(path: Path) -> Stream:
    """Memory-map ``path`` and split it into header and frames.

    Raises
    ------
    M4vError
        If the file is empty or contains no VOP start code.
    """
    with path.open("rb") as handle:
        try:
            mm = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        except ValueError as exc:  # mmap refuses empty files
            raise M4vError(f"{path} is empty. Re-run normalize.") from exc
    starts = _frame_starts(mm)
    if not starts:
        raise M4vError(
            f"{path} contains no MPEG-4 video frames (no 00 00 01 B6). "
            "Was it produced by `moshpit-menagerie normalize`?"
        )
    view = memoryview(mm)
    bounds = [*starts, len(mm)]
    frames = [
        Frame(i, _frame_type(mm, starts[i]), view[bounds[i] : bounds[i + 1]])
        for i in range(len(starts))
    ]
    return Stream(bytes(view[: starts[0]]), frames, mm)


def join(header: bytes, frames: list[Frame]) -> bytes:
    """Concatenate ``header`` and the frame payloads."""
    return b"".join([header, *(f.data for f in frames)])


def write_stream(path: Path, header: bytes, frames: list[Frame]) -> None:
    """Write ``header`` + ``frames`` to ``path`` without building one big bytes object."""
    with path.open("wb") as out:
        out.write(header)
        for frame in frames:
            out.write(frame.data)


def _frame_starts(mm: mmap.mmap) -> list[int]:
    """Offsets where each frame begins, including any header blocks before its VOP."""
    vops: list[int] = []
    pos = mm.find(VOP_START)
    while pos != -1:
        vops.append(pos)
        pos = mm.find(VOP_START, pos + len(VOP_START))
    if not vops:
        return []
    starts = [_first_frame_start(mm, vops[0])]
    for vop in vops[:-1]:
        # first start code after this VOP's header byte = end of its data
        starts.append(_next_start_code(mm, vop + len(VOP_START) + 1))
    return starts


def _first_frame_start(mm: mmap.mmap, first_vop: int) -> int:
    """Start of frame 0: the first start code after the VOL header (else the VOP itself)."""
    pos = mm.find(START_PREFIX)
    while pos != -1 and pos < first_vop:
        code = mm[pos + 3]
        if 0x20 <= code <= 0x2F:  # video_object_layer_start_code
            return _next_start_code(mm, pos + 4)
        pos = mm.find(START_PREFIX, pos + 3)
    return first_vop


def _next_start_code(mm: mmap.mmap, pos: int) -> int:
    """Offset of the next real MPEG-4 start code at or after ``pos``.

    Only codes a header can start with (00-2F video objects/layers, B0-B6) count, so a
    stray ``00 00 01`` in payload bytes cannot split a frame.
    """
    found = mm.find(START_PREFIX, pos)
    while found != -1:
        code = mm[found + 3] if found + 3 < len(mm) else 0xB6
        if code <= 0x2F or 0xB0 <= code <= 0xB6:
            return found
        found = mm.find(START_PREFIX, found + 3)
    return len(mm)


def _frame_type(mm: mmap.mmap, start: int) -> FrameType:
    """Read ``vop_coding_type`` from the byte after the VOP start code."""
    vop_pos = mm.find(VOP_START, start)  # start may point at a GOV header
    return FrameType(mm[vop_pos + len(VOP_START)] >> 6)
