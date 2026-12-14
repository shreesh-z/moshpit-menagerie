from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from moshpit_menagerie.mv.entries import fcode_pair, read_entries, write_entries
from moshpit_menagerie.mv.field import FieldError, MotionField, fcode_range
from moshpit_menagerie.mv.store import load_field, save_field


def make(frames: int = 4, rows: int = 3, cols: int = 5, value: int = 0) -> MotionField:
    vectors = np.full((frames, rows, cols, 2), value, dtype=np.int16)
    return MotionField(vectors, np.ones((frames, rows, cols), dtype=bool), 25.0)


def test_shape_validation() -> None:
    with pytest.raises(FieldError):
        MotionField(np.zeros((2, 3, 4), np.int16), np.ones((2, 3), bool), 25.0)
    with pytest.raises(FieldError):
        MotionField(np.zeros((2, 3, 4, 2), np.int16), np.ones((2, 3, 5), bool), 25.0)


def test_resample_space_keeps_constants_and_ramps() -> None:
    field = make(value=7)
    big = field.resample_space(6, 10)
    assert big.grid == (6, 10) and (big.vectors == 7).all()
    ramp = make(1, 1, 4)
    ramp.vectors[0, 0, :, 0] = [0, 10, 20, 30]
    up = ramp.resample_space(1, 8).vectors[0, 0, :, 0]
    assert (np.diff(up) >= 0).all() and up[0] == 0 and up[-1] == 30
    assert field.resample_space(3, 5) is field


def test_resample_time_modes() -> None:
    field = make(frames=4)
    for t in range(4):
        field.vectors[t] = t
    assert field.resample_time(8, "loop").vectors[:, 0, 0, 0].tolist() == [0, 1, 2, 3, 0, 1, 2, 3]
    assert field.resample_time(7, "pingpong").vectors[:, 0, 0, 0].tolist() == [0, 1, 2, 3, 2, 1, 0]
    stretched = field.resample_time(7, "stretch").vectors[:, 0, 0, 0]
    assert stretched.tolist() == [0, 0, 1, 2, 2, 2, 3]  # halves round to even (np.rint)
    assert stretched[0] == 0 and stretched[-1] == 3 and (np.diff(stretched) >= 0).all()
    with pytest.raises(FieldError, match="Unknown time mode"):
        field.resample_time(3, "sideways")  # type: ignore[arg-type]


def test_blend_gain_mask_clip() -> None:
    a, b = make(value=0), make(value=100)
    assert a.blend(b, 0.25).vectors[0, 0, 0, 0] == 25
    weights = np.zeros((3, 5), np.float32)
    weights[:, 0] = 1.0
    blended = a.blend(b, weights).vectors
    assert blended[0, 0, 0, 0] == 100 and blended[0, 0, 1, 0] == 0
    assert b.gain(1.5).vectors[0, 0, 0, 0] == 150
    keep = np.zeros((3, 5), bool)
    keep[0] = True
    assert b.mask(keep).vectors[0, 1, 0, 0] == 0 and b.mask(keep).vectors[0, 0, 0, 0] == 100
    lo, hi = fcode_range(1)
    assert (lo, hi) == (-32, 31)
    assert b.clip_fcode(1).vectors.max() == 31
    with pytest.raises(FieldError, match="resample"):
        a.blend(make(frames=2))


def test_stretch_ignores_invalid_frames_instead_of_diluting() -> None:
    field = make(frames=3, value=10)
    field.valid[0] = False  # like an I-frame
    out = field.resample_time(5, "stretch")
    assert out.vectors[1, 0, 0, 0] == 10  # between invalid frame 0 and valid frame 1
    assert not out.valid[0].any() and out.valid[1:].all()


def test_gain_saturates_instead_of_wrapping() -> None:
    assert make(value=30000).gain(3).vectors.max() == 32767


def test_blend_ignores_invalid_donor_vectors() -> None:
    a, b = make(value=0), make(value=100)
    b.valid[:] = False
    assert (a.blend(b, 1.0).vectors == 0).all()


def test_store_roundtrip(tmp_path: Path) -> None:
    field = make(value=5)
    path = tmp_path / "f.npz"
    save_field(path, field, {"source": "x.mp4"})
    again, meta = load_field(path)
    assert np.array_equal(again.vectors, field.vectors) and again.fps == 25.0
    assert meta["source"] == "x.mp4" and meta["units"] == "half-pel"
    (tmp_path / "bad.npz").write_bytes(b"nope")
    with pytest.raises(FieldError, match="not a motion field"):
        load_field(tmp_path / "bad.npz")


def test_entries_single_none_and_four_mv() -> None:
    forward = [
        [[1, 2], None, [[4, 4], [6, 6], None, [8, 8]]],
    ]
    vec, valid, four = read_entries(forward)
    assert valid.tolist() == [[True, False, True]]
    assert vec[0, 0].tolist() == [1, 2] and vec[0, 2].tolist() == [6, 6]  # mean of 4-MV
    new = vec.copy()
    new[0, 0] = [10, 20]
    new[0, 2] = [7, 5]  # mean moves by (+1, -1)
    assert write_entries(forward, vec, new, four) == 2
    assert forward[0][0] == [10, 20]
    assert forward[0][2] == [[5, 3], [7, 5], None, [9, 7]]
    assert forward[0][1] is None


def test_fcode_pair_accepts_one_or_two_numbers() -> None:
    assert fcode_pair([6]) == (6, 6)
    assert fcode_pair([5, 7]) == (5, 7)
