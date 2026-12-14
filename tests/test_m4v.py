from __future__ import annotations

from pathlib import Path

import pytest

from moshpit_menagerie.bitstream.m4v import (
    GOV_START,
    USER_DATA_START,
    VOP_START,
    FrameType,
    M4vError,
    read_stream,
    write_stream,
)

VOS_START = b"\x00\x00\x01\xb0"  # stock ffmpeg repeats VOS+VOL before each later I-frame


def test_split_and_join_is_byte_identical(gop_m4v: Path) -> None:
    stream = read_stream(gop_m4v)
    assert stream.join() == gop_m4v.read_bytes()
    assert len(stream.frames) == 100


def test_frame_types_follow_the_gop(gop_m4v: Path) -> None:
    types = [f.type for f in read_stream(gop_m4v).frames]
    assert types[0] == FrameType.I
    assert [i for i, t in enumerate(types) if t == FrameType.I] == list(range(0, 100, 10))
    assert FrameType.B not in types


def test_header_blocks_travel_with_their_i_frame(gop_m4v: Path) -> None:
    frames = read_stream(gop_m4v).frames
    for f in frames:
        data = bytes(f.data)
        if f.type == FrameType.P:  # no GOV / user data trailing a P-frame
            assert GOV_START not in data and USER_DATA_START not in data
        elif f.index > 0:  # later I-frames start with their own header blocks
            assert data.startswith((VOS_START, USER_DATA_START, GOV_START))
        assert VOP_START in data


def test_write_stream_roundtrip(gop_m4v: Path, tmp_path: Path) -> None:
    stream = read_stream(gop_m4v)
    out = tmp_path / "copy.m4v"
    write_stream(out, stream.header, stream.frames)
    assert out.read_bytes() == gop_m4v.read_bytes()


def test_rejects_garbage(tmp_path: Path) -> None:
    bad = tmp_path / "bad.m4v"
    bad.write_bytes(b"not a video")
    with pytest.raises(M4vError, match="no MPEG-4 video frames"):
        read_stream(bad)
    empty = tmp_path / "empty.m4v"
    empty.write_bytes(b"")
    with pytest.raises(M4vError, match="empty"):
        read_stream(empty)
