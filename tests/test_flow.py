from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pytest

from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core import rawvideo
from moshpit_menagerie.core.hw import detect
from moshpit_menagerie.mv import flow


def test_work_size_is_a_multiple_of_8() -> None:
    assert flow.work_size(1920, 1080) == (512, 288)
    assert flow.work_size(320, 200) == (320, 200)
    w, h = flow.work_size(1000, 563)
    assert w % 8 == 0 and h % 8 == 0


def test_flow_to_vectors_pools_scales_and_clamps() -> None:
    uniform = np.zeros((64, 128, 2), np.float32)
    uniform[..., 0] = 2.0  # 2 px at working size = 8 px on a 4x bigger target = 16 half-pel
    uniform[..., 1] = -1.0
    vec = flow.flow_to_vectors(uniform, (8, 16), (512, 256))
    assert vec.shape == (8, 16, 2) and (vec[..., 0] == 16).all() and (vec[..., 1] == -8).all()
    huge = np.full((16, 16, 2), 1e4, np.float32)
    assert flow.flow_to_vectors(huge, (1, 1), (16, 16)).max() == 1023  # f_code 6 ceiling


def test_auto_estimator_never_crashes_and_names_what_it_uses(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    estimator = flow.make_estimator("auto", (64, 64))
    prev = np.random.default_rng(0).integers(0, 255, (64, 64, 3), dtype=np.uint8)
    assert estimator.estimate(prev, prev).shape == (64, 64, 2)
    assert estimator.name in flow.AUTO_ORDER


def test_explicit_unavailable_backend_warns_once_and_falls_back(
    caplog: pytest.LogCaptureFixture,
) -> None:
    estimator = flow.make_estimator("nvof", (64, 64))
    assert estimator.name in ("nvof", "farneback")
    if estimator.name == "farneback":
        assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1
        assert "nvof" in caplog.text


def test_raft_needs_opt_in_for_the_download() -> None:
    if flow._cached is None:  # pragma: no cover
        pytest.skip()
    try:
        flow.Raft(allow_download=False)
    except flow.FlowUnavailable as exc:
        assert "allow_download" in str(exc) or "torch" in str(exc)
    else:
        pytest.skip("RAFT weights are already cached on this machine")


def test_runtime_failure_switches_backend_with_one_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Broken(flow.FlowEstimator):
        name = "broken"

        def estimate(self, prev: flow.Image, cur: flow.Image) -> flow.Flow:
            raise RuntimeError("CUDA exploded")

    chain = flow.FallbackEstimator([Broken(), flow.FarnebackCpu()])
    img = np.zeros((64, 64, 3), np.uint8)
    for _ in range(3):
        assert chain.estimate(img, img).shape == (64, 64, 2)
    assert chain.name == "farneback"
    assert caplog.text.count("Falling back") == 1


def test_flow_of_a_textured_pan_is_the_panning_vector(textured_pan: Path) -> None:
    field = flow.flow_field(textured_pan, target_size=(640, 368))
    assert field.grid == (23, 40) and field.n_frames == 50
    assert not field.valid[0].any() and field.valid[1:].all()
    inner = field.vectors[1:, 2:-2, 2:-2].reshape(-1, 2).astype(float)
    assert np.median(inner, axis=0).tolist() == [8.0, 4.0]  # 4 px, 2 px in half-pel
    assert np.abs(inner.mean(axis=0) - [8, 4]).max() < 0.3


@pytest.mark.ffglitch
def test_flow_matches_the_codec_vectors(textured_pan: Path, ffglitch_dir: str) -> None:
    from moshpit_menagerie.mv.extract import extract_codec_field
    from moshpit_menagerie.mv.ffedit_io import Job

    cfg.set_value("gpu_backend", "cpu")
    codec = extract_codec_field(textured_pan, job=Job(ffglitch_dir))
    field = flow.flow_field(textured_pan, target_size=(640, 368))
    assert codec.grid == field.grid
    c = codec.vectors[1:, 2:-2, 2:-2].reshape(-1, 2).astype(float)
    f = field.vectors[1:, 2:-2, 2:-2].reshape(-1, 2).astype(float)
    assert np.abs(np.median(c, axis=0) - np.median(f, axis=0)).max() <= 1  # same sign and units


def test_iter_frames_shapes_and_early_close(textured_pan: Path) -> None:
    frames = rawvideo.iter_frames(textured_pan, 160, 96, "gray")
    first = next(frames)
    assert first.shape == (96, 160) and first.flags.writeable
    frames.close()  # stops ffmpeg quietly
    assert sum(1 for _ in rawvideo.iter_frames(textured_pan, 64, 48, "rgb24")) == 50


def test_gpu_decode_failure_falls_back_to_cpu(
    textured_pan: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    profile = detect()
    if profile.backend == "cpu":
        pytest.skip("no GPU backend to fail")
    monkeypatch.setattr(
        rawvideo,
        "gpu_decode_cmd",
        lambda *a, **k: ["ffmpeg", "-i", "/does/not/exist.mp4", "-f", "null", "-"],
    )
    n = sum(1 for _ in rawvideo.iter_frames(textured_pan, 64, 48, "gray", profile=profile))
    assert n == 50 and caplog.text.count("Falling back to the CPU") == 1


@pytest.mark.gpu
def test_raft_flow_has_the_right_sign_and_units(textured_pan: Path) -> None:
    try:
        flow.Raft(allow_download=False)
    except flow.FlowUnavailable as exc:
        pytest.skip(str(exc))
    field = flow.flow_field(textured_pan, target_size=(640, 368), backend="raft")
    inner = field.vectors[1:, 2:-2, 2:-2].reshape(-1, 2).astype(float)
    assert np.abs(np.median(inner, axis=0) - [8, 4]).max() <= 1.5  # RAFT-small underestimates a bit
