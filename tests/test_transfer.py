from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core import pipeline
from moshpit_menagerie.core.recipe import InputRef, Recipe, Step
from moshpit_menagerie.modes.base import ParamError, get_mode
from moshpit_menagerie.modes.transfer.base import TransferParams, spatial_weights, transfer_fields
from moshpit_menagerie.mv.field import MotionField
from moshpit_menagerie.mv.store import save_field


def field(
    value: int, frames: int = 10, rows: int = 4, cols: int = 6, fps: float = 10.0
) -> MotionField:
    vec = np.full((frames, rows, cols, 2), value, np.int16)
    valid = np.ones((frames, rows, cols), bool)
    valid[0] = False
    return MotionField(vec, valid, fps)


def params(**kw: object) -> TransferParams:
    return get_mode("transfer").Params.from_dict(kw)  # type: ignore[return-value]


def test_blend_formula_and_gain() -> None:
    out = transfer_fields(field(10), field(100), params(weight=0.5, gain=2.0))
    assert out.vectors[3, 0, 0, 0] == 105  # 0.5*10 + 0.5*(2*100)
    assert not out.valid[0].any()  # validity comes from the target
    full = transfer_fields(field(10), field(100), params())
    assert full.vectors[3, 0, 0, 0] == 100


def test_source_is_fitted_to_target_grid_and_length() -> None:
    src = field(50, frames=4, rows=2, cols=3)
    out = transfer_fields(field(0, frames=10, rows=8, cols=12), src, params())
    assert out.vectors.shape == (10, 8, 12, 2) and out.vectors[5, 3, 3, 0] == 50
    looped = transfer_fields(field(0), field(7, frames=3), params(time_mode="loop"))
    assert looped.n_frames == 10


def test_spatial_rectangle_and_time_regions() -> None:
    mask = spatial_weights((4, 6), params(mask_x1=0.5))
    assert mask[:, :3].all() and not mask[:, 3:].any()
    out = transfer_fields(field(0), field(100), params(mask_x1=0.5, regions=["0.3:0.6"]))
    assert out.vectors[4, 0, 0, 0] == 100 and out.vectors[4, 0, 5, 0] == 0  # in time, right half
    assert out.vectors[8, 0, 0, 0] == 0  # outside the time region


def test_missing_source_is_a_clear_error(clip_a: Path, tmp_path: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    recipe = pipeline.build_recipe("transfer", clip_a, {}, 0)
    with pytest.raises(ParamError, match="source=PATH"):
        pipeline.execute(recipe, tmp_path / "o.mp4")
    bad = pipeline.build_recipe("flow_warp", clip_a, {"source": str(tmp_path / "nope.mp4")}, 0)
    with pytest.raises(ParamError, match="does not exist"):
        pipeline.execute(bad, tmp_path / "o.mp4")


def test_recipe_hashes_the_source(clip_a: Path, clip_b: Path) -> None:
    recipe = pipeline.build_recipe("flow_transfer", clip_a, {"source": str(clip_b)}, 0)
    assert [i.role for i in recipe.inputs] == ["input", "source"]


def test_warp_must_be_the_only_step(clip_a: Path, clip_b: Path, tmp_path: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    recipe = Recipe(
        0, [Step("flow_warp", {"source": str(clip_b)}), Step("drift", {})],
        [InputRef("input", str(clip_a), "")],
    )  # fmt: skip
    with pytest.raises(ParamError, match="only step"):
        pipeline.execute(recipe, tmp_path / "o.mp4")


pytestmark_ffglitch = pytest.mark.ffglitch


@pytest.mark.ffglitch
def test_codec_transfer_writes_the_blended_vectors(
    clip_a: Path, textured_pan: Path, ffglitch_dir: str, tmp_path: Path
) -> None:
    from moshpit_menagerie.mv import ffedit_io as io
    from moshpit_menagerie.mv.ffedit_io import Job

    cfg.set_value("gpu_backend", "cpu")
    cfg.set_value("ffglitch_dir", ffglitch_dir)
    job = Job(ffglitch_dir)
    donor = io.export_field(_normalized(textured_pan, ffglitch_dir), job=job)
    save_field(tmp_path / "donor.npz", donor)
    kept = tmp_path / "t.m4v"
    pipeline.execute(
        pipeline.build_recipe("transfer", clip_a, {"source": str(tmp_path / "donor.npz"),
                                                    "mask_x1": 0.5}, 1),
        tmp_path / "t.mp4", keep_m4v=kept,
    )  # fmt: skip
    result = io.export_field(kept, job=job)
    target = io.export_field(_normalized(clip_a, ffglitch_dir), job=job)
    left, right = slice(0, 10), slice(10, 20)  # 20 macroblock columns: left half carries the donor
    assert np.array_equal(result.vectors[1:, :, right], target.vectors[1:, :, right])
    assert not np.array_equal(result.vectors[1:, :, left], target.vectors[1:, :, left])
    fitted = donor.resample_space(*target.grid).resample_time(target.n_frames, "stretch")
    ok = fitted.valid[1:, :, left]  # only macroblocks the donor has a vector for
    assert ok.mean() > 0.9
    assert np.array_equal(result.vectors[1:, :, left][ok], fitted.vectors[1:, :, left][ok])


def _normalized(clip: Path, ffglitch_dir: str) -> Path:
    from moshpit_menagerie.core.normalize import normalize

    return normalize(clip, ffglitch_dir=ffglitch_dir).path


@pytest.mark.ffglitch
@pytest.mark.parametrize("mode", ["transfer", "flow_transfer"])
def test_transfer_modes_render_deterministically(
    mode: str, clip_a: Path, textured_pan: Path, ffglitch_dir: str, tmp_path: Path
) -> None:
    cfg.set_value("gpu_backend", "cpu")
    cfg.set_value("ffglitch_dir", ffglitch_dir)
    outs = []
    for name in ("one", "two"):
        recipe = pipeline.build_recipe(mode, clip_a, {"source": str(textured_pan)}, 4)
        result = pipeline.execute(
            recipe, tmp_path / f"{name}.mp4", keep_m4v=tmp_path / f"{name}.m4v"
        )
        assert result.output.stat().st_size > 0
        outs.append((tmp_path / f"{name}.m4v").read_bytes())
    assert outs[0] == outs[1]
