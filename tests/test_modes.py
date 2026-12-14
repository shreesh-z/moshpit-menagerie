"""Mode tests run on synthetic frame lists: modes are pure, so no media is needed."""

from __future__ import annotations

import numpy as np
import pytest

from moshpit_menagerie.bitstream.m4v import Frame, FrameType
from moshpit_menagerie.modes.base import (
    FrameMode,
    ModeContext,
    ParamError,
    all_modes,
    get_mode,
    param_specs,
    region_slices,
)

FPS = 10.0


def frames(pattern: str) -> list[Frame]:
    """'IPPP' -> frames whose bytes are their index, so order changes are visible."""
    kinds = {"I": FrameType.I, "P": FrameType.P}
    return [Frame(i, kinds[c], bytes([i])) for i, c in enumerate(pattern)]


def ids(fs: list[Frame]) -> list[int]:
    return [f.data[0] for f in fs]


def ctx(seed: int = 0, clip_b: list[Frame] | None = None) -> ModeContext:
    return ModeContext(np.random.default_rng(seed), FPS, lambda _p: clip_b or [])


def run(name: str, fs: list[Frame], seed: int = 0, clip_b: list[Frame] | None = None,
        **params: object) -> list[Frame]:  # fmt: skip
    mode = get_mode(name)
    return mode.apply(fs, mode.Params.from_dict(params), ctx(seed, clip_b))


def test_registry_has_all_classic_modes() -> None:
    names = {m.name for m in all_modes() if m.category == "classic"}
    assert names >= {"melt", "bloom", "hold_and_bleed", "stutter", "rewind_smear",
                     "cross_mosh", "pulse", "splice_swap"}  # fmt: skip


def test_melt_drops_later_i_frames_only() -> None:
    out = run("melt", frames("IPPIPPIPP"))
    assert ids(out) == [0, 1, 2, 4, 5, 7, 8]
    assert ids(run("melt", frames("IPPIPP"), keep_first_i=False)) == [1, 2, 4, 5]


def test_melt_requests_a_gop() -> None:
    mode = get_mode("melt")
    assert mode.gop(mode.Params.from_dict({"gop": 12})) == 12
    assert get_mode("bloom").gop(get_mode("bloom").Params()) is None


def test_bloom_repeats_the_chosen_p_frame() -> None:
    out = run("bloom", frames("IPPPP"), frame_index=2, repeats=3)
    assert ids(out) == [0, 1, 2, 2, 2, 2, 3, 4]


def test_bloom_spacing_interleaves_originals() -> None:
    out = run("bloom", frames("IPPPPP"), frame_index=1, repeats=2, spacing=2)
    assert ids(out) == [0, 1, 1, 2, 1, 3, 4, 5]


def test_hold_and_bleed() -> None:
    out = run("hold_and_bleed", frames("IPPPPPPP"), hold_len=2, burst_len=3, play_len=1)
    # I kept, P1+P2 dropped, P3 x3, one normal frame (4), then the rest
    assert ids(out) == [0, 3, 3, 3, 4, 5, 6, 7]


def test_stutter_only_permutes_p_frames() -> None:
    fs = frames("IPPPPPPPP")
    out = run("stutter", fs, seed=3, window=4, swap_prob=1.0)
    assert out[0].type == FrameType.I and sorted(ids(out)) == sorted(ids(fs))
    assert ids(out) != ids(fs)
    assert ids(run("stutter", fs, window=4, swap_prob=0.0)) == ids(fs)


def test_rewind_smear_reverses_p_order() -> None:
    assert ids(run("rewind_smear", frames("IPPPP"))) == [0, 4, 3, 2, 1]
    assert ids(run("rewind_smear", frames("IPPPPP"), chunk=2)) == [0, 2, 1, 4, 3, 5]


def test_pulse_duplicates_on_the_beat() -> None:
    # 120 bpm = a beat every 0.5 s = every 5 frames at 10 fps
    out = run("pulse", frames("I" + "P" * 11), bpm=120.0, division=1, depth=2)
    assert ids(out).count(5) == 3 and ids(out).count(10) == 3 and ids(out).count(6) == 1


def test_pulse_swing_delays_odd_pulses() -> None:
    out = run("pulse", frames("I" + "P" * 11), bpm=120.0, division=1, depth=1, swing=0.4)
    assert ids(out).count(5) == 1 and ids(out).count(7) == 2  # 5 + 0.4*5 = 7


def test_cross_mosh_swaps_p_frames_but_keeps_i() -> None:
    b = [Frame(i, FrameType.P, bytes([100 + i])) for i in range(2)]
    mode = get_mode("cross_mosh")
    params = mode.Params.from_dict({"clip_b": "b.mp4", "offset": 1})
    out = mode.apply(frames("IPPPP"), params, ctx(clip_b=b))
    assert ids(out) == [0, 101, 100, 101, 100]  # B loops; the I-frame stays A's


def test_cross_mosh_length_limits_replacement() -> None:
    b = [Frame(0, FrameType.P, bytes([100]))]
    mode = get_mode("cross_mosh")
    params = mode.Params.from_dict({"clip_b": "b.mp4", "length": 2})
    assert ids(mode.apply(frames("IPPPP"), params, ctx(clip_b=b))) == [0, 100, 100, 3, 4]


def test_splice_swap_is_seeded() -> None:
    b = [Frame(0, FrameType.P, bytes([100 + i])) for i in range(3)]
    mode = get_mode("splice_swap")
    params = mode.Params.from_dict({"clip_b": "b.mp4", "p_mix": 0.5})
    first = ids(mode.apply(frames("I" + "P" * 20), params, ctx(7, b)))
    again = ids(mode.apply(frames("I" + "P" * 20), params, ctx(7, b)))
    other = ids(mode.apply(frames("I" + "P" * 20), params, ctx(8, b)))
    assert first == again and first != other and any(i >= 100 for i in first)


def test_missing_clip_b_is_a_clear_error() -> None:
    with pytest.raises(ParamError, match="clip_b"):
        run("cross_mosh", frames("IPP"))


def test_regions_limit_the_effect() -> None:
    # fps 10: region 0.3:0.6 = frames 3..5 only
    out = run("rewind_smear", frames("IPPPPPPP"), regions=["0.3:0.6"])
    assert ids(out) == [0, 1, 2, 5, 4, 3, 6, 7]


def test_region_slices_clip_overlaps() -> None:
    slices = region_slices(100, 10.0, ((0.0, 2.0), (1.5, 3.0)))
    assert slices == [slice(0, 20), slice(20, 30)]


def test_every_mode_is_deterministic_per_seed() -> None:
    b = [Frame(0, FrameType.P, bytes([100 + i])) for i in range(4)]
    for mode in all_modes():
        if not isinstance(mode, FrameMode):
            continue  # vector modes are tested in test_vector_modes.py
        extra = (
            {"clip_b": "b.mp4"} if "clip_b" in {s.name for s in param_specs(mode.Params)} else {}
        )
        params = mode.Params.from_dict(extra)
        a = mode.apply(frames("I" + "P" * 30), params, ctx(5, b))
        c = mode.apply(frames("I" + "P" * 30), params, ctx(5, b))
        assert [(f.index, bytes(f.data)) for f in a] == [(f.index, bytes(f.data)) for f in c]


def test_param_validation() -> None:
    cls = get_mode("bloom").Params
    with pytest.raises(ParamError, match="between"):
        cls.from_dict({"repeats": 0})
    with pytest.raises(ParamError, match="Unknown parameter"):
        cls.from_dict({"nope": 1})
    with pytest.raises(ParamError, match="expects int"):
        cls.from_dict({"repeats": "many"})
    assert cls.from_dict({"repeats": "7"}).repeats == 7  # type: ignore[attr-defined]
    with pytest.raises(ParamError, match="START:END"):
        cls.from_dict({"regions": ["12"]})
