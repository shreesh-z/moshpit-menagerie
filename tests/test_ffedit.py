"""Tests against the real ffedit (skipped when no ffglitch directory is configured)."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import numpy as np
import pytest

from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core import pipeline
from moshpit_menagerie.core.recipe import Recipe, Step
from moshpit_menagerie.mv import ffedit_io as io
from moshpit_menagerie.mv.ffedit_io import Job

pytestmark = pytest.mark.ffglitch

STEPS = [
    {"mode": "vortex", "params": {"strength": 6.0}},
    {"mode": "viscous", "params": {"window": 4}},
    {"mode": "noise_flow", "params": {}},
]


@pytest.fixture
def job(ffglitch_dir: str) -> Job:
    return Job(ffglitch_dir)


def decoded_md5(m4v: Path) -> str:
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(m4v), "-f", "framemd5", "-"],
                         capture_output=True, text=True, check=True).stdout  # fmt: skip
    return hashlib.md5(out.encode()).hexdigest()


@pytest.mark.skipif(not io.script_supported(), reason="no libpython for ffedit scripting")
def test_script_and_json_export_agree(ffgac_m4v: Path, job: Job) -> None:
    script = io.export_field(ffgac_m4v, backend="script", job=job)
    as_json = io.export_field(ffgac_m4v, backend="json", job=job)
    assert script.vectors.shape == (100, 15, 20, 2)
    assert np.array_equal(script.vectors, as_json.vectors)
    assert np.array_equal(script.valid, as_json.valid)
    assert not script.valid[0].any() and script.valid[1:].all()  # I-frame has no vectors
    assert script.fps == 25.0


@pytest.mark.parametrize("backend", ["script", "json"])
def test_roundtrip_is_byte_identical_and_decodes_the_same(
    backend: str, ffgac_m4v: Path, job: Job, tmp_path: Path
) -> None:
    if backend == "script" and not io.script_supported():
        pytest.skip("no libpython for ffedit scripting")
    field = io.export_field(ffgac_m4v, backend=backend, job=job)  # type: ignore[arg-type]
    out = tmp_path / "rt.m4v"
    io.apply_field(ffgac_m4v, out, field, backend=backend, job=job)  # type: ignore[arg-type]
    assert out.read_bytes() == ffgac_m4v.read_bytes()
    assert decoded_md5(out) == decoded_md5(ffgac_m4v)


@pytest.mark.skipif(not io.script_supported(), reason="no libpython for ffedit scripting")
def test_steps_give_identical_bytes_on_both_backends(
    ffgac_m4v: Path, job: Job, tmp_path: Path
) -> None:
    outs = {}
    for backend in ("script", "json"):
        out = tmp_path / f"{backend}.m4v"
        used = io.apply_steps(ffgac_m4v, out, STEPS, 7, backend=backend, job=job)  # type: ignore[arg-type]
        assert used == backend
        outs[backend] = out.read_bytes()
    assert outs["script"] == outs["json"] != ffgac_m4v.read_bytes()
    assert decoded_md5(tmp_path / "script.m4v") != decoded_md5(ffgac_m4v)


def test_different_seed_changes_noise(ffgac_m4v: Path, job: Job, tmp_path: Path) -> None:
    noise = [{"mode": "noise_flow", "params": {}}]
    a, b, c = (tmp_path / n for n in "abc")
    io.apply_steps(ffgac_m4v, a, noise, 1, job=job)
    io.apply_steps(ffgac_m4v, b, noise, 1, job=job)
    io.apply_steps(ffgac_m4v, c, noise, 2, job=job)
    assert a.read_bytes() == b.read_bytes() != c.read_bytes()


def test_applied_field_is_what_ffedit_reads_back(ffgac_m4v: Path, job: Job, tmp_path: Path) -> None:
    field = io.export_field(ffgac_m4v, job=job)
    doubled = field.gain(2.0).clip_fcode(6)
    out = tmp_path / "x2.m4v"
    io.apply_field(ffgac_m4v, out, doubled, job=job)
    back = io.export_field(out, job=job)
    assert np.array_equal(back.vectors[1:], doubled.vectors[1:])
    assert back.vectors.any()


def test_vectors_are_clamped_to_the_fcode_range(ffgac_m4v: Path, job: Job, tmp_path: Path) -> None:
    out = tmp_path / "far.m4v"
    # nine drifts of 64 px = 1152 half-pel: beyond the f_code 6 limit of +1023 / -1024
    steps = [{"mode": "drift", "params": {"dx": 64.0, "dy": -64.0}}] * 9
    io.apply_steps(ffgac_m4v, out, steps, 0, job=job)
    vectors = io.export_field(out, job=job).vectors
    assert vectors[1:, ..., 0].max() == 1023  # it hit the ceiling instead of wrapping
    assert vectors[1:, ..., 1].min() == -1024
    assert decoded_md5(out)  # still decodes


def test_auto_falls_back_to_json_without_libpython(
    ffgac_m4v: Path, job: Job, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    monkeypatch.setattr(io, "find_libpython", lambda: None)
    used = io.apply_steps(ffgac_m4v, tmp_path / "o.m4v", STEPS[:1], 0, backend="auto", job=job)
    assert used == "json" and "JSON backend" in caplog.text


def test_generated_script_is_tiny(tmp_path: Path) -> None:
    text = io.generate_script(tmp_path / "s.py").read_text()
    assert "script_runtime" in text and len(text.splitlines()) <= 3


def make_recipe(clip: Path, steps: list[Step], seed: int = 3) -> Recipe:
    return Recipe(seed=seed, steps=steps, inputs=[pipeline.InputRef("input", str(clip), "")])


def test_vector_recipe_end_to_end_is_deterministic(
    clip_a: Path, ffglitch_dir: str, tmp_path: Path
) -> None:
    cfg.set_value("gpu_backend", "cpu")
    cfg.set_value("ffglitch_dir", ffglitch_dir)
    recipe = make_recipe(clip_a, [Step("vortex", {"strength": 5.0}), Step("viscous", {})])
    kept = []
    for name in ("one", "two"):
        out = tmp_path / f"{name}.mp4"
        result = pipeline.execute(recipe, out, keep_m4v=tmp_path / f"{name}.m4v")
        assert out.stat().st_size > 0 and result.recipe.is_file()
        kept.append((tmp_path / f"{name}.m4v").read_bytes())
    assert kept[0] == kept[1]


def test_mixed_classic_and_vector_stages(clip_a: Path, ffglitch_dir: str, tmp_path: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    cfg.set_value("ffglitch_dir", ffglitch_dir)
    steps = [Step("bloom", {"repeats": 10}), Step("drift", {"dx": 2.0}), Step("stutter", {})]
    recipe = make_recipe(clip_a, steps)
    outs = []
    for name in ("one", "two"):
        keep = tmp_path / f"{name}.m4v"
        pipeline.execute(recipe, tmp_path / f"{name}.mp4", keep_m4v=keep)
        outs.append(keep.read_bytes())
    assert outs[0] == outs[1]
    assert [g[0] for g in pipeline.group_steps(steps)] == ["frame", "vector", "frame"]
