from __future__ import annotations

import contextlib
import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core import pipeline
from moshpit_menagerie.render.warp_gpu import CvWarper, TorchWarper, WarpSettings, make_warper

W, H = 64, 48


def image(seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = rng.integers(0, 255, (H // 4, W // 4, 3), dtype=np.uint8)
    return np.kron(base, np.ones((4, 4, 1), dtype=np.uint8))  # blocky but smooth enough


def shift_flow(dx: float, dy: float) -> np.ndarray:
    flow = np.zeros((H, W, 2), np.float32)
    flow[..., 0], flow[..., 1] = dx, dy
    return flow


def warpers(s: WarpSettings) -> list[object]:
    out: list[object] = [CvWarper((W, H), s)]
    with contextlib.suppress(ImportError):
        out.append(TorchWarper((W, H), s, device="cpu"))
    return out


@pytest.mark.parametrize("index", [0, 1])
def test_zero_flow_changes_nothing(index: int) -> None:
    s = WarpSettings(feedback=0.9)
    ws = warpers(s)
    if index >= len(ws):
        pytest.skip("torch not installed")
    warper = ws[index]
    a, b = image(1), image(2)
    warper.step(a, shift_flow(0, 0), True)  # type: ignore[attr-defined]
    out = warper.step(b, shift_flow(0, 0), True)  # type: ignore[attr-defined]
    expected = 0.9 * a.astype(float) + 0.1 * b.astype(float)  # buffer = fb*old + (1-fb)*new
    assert np.abs(out.astype(float) - expected).max() <= 1.0


@pytest.mark.parametrize("index", [0, 1])
def test_flow_displaces_the_buffer(index: int) -> None:
    s = WarpSettings(feedback=1.0)  # buffer only: pure advection
    ws = warpers(s)
    if index >= len(ws):
        pytest.skip("torch not installed")
    warper = ws[index]
    a = image(3)
    warper.step(a, shift_flow(0, 0), True)  # type: ignore[attr-defined]
    out = warper.step(image(4), shift_flow(4, 0), True)  # type: ignore[attr-defined]
    # out(p) = buffer(p + (4, 0)): the picture moved 4 px to the left
    assert np.array_equal(out[:, : W - 4], a[:, 4:])


def test_cpu_and_torch_warpers_agree() -> None:
    if len(warpers(WarpSettings())) < 2:
        pytest.skip("torch not installed")
    s = WarpSettings(feedback=0.8, decay=0.02, mix=0.7, strength=1.5)
    cv, th = CvWarper((W, H), s), TorchWarper((W, H), s, device="cpu")
    rng = np.random.default_rng(0)
    for t in range(6):
        frame = image(t)
        flow = rng.normal(0, 2, (H // 2, W // 2, 2)).astype(np.float32)
        a, b = cv.step(frame, flow, True), th.step(frame, flow, True)
        assert np.abs(a.astype(float) - b.astype(float)).mean() < 1.5


def test_inactive_frames_pass_through_and_reset_the_buffer() -> None:
    cv = CvWarper((W, H), WarpSettings(feedback=0.99))
    a, b = image(5), image(6)
    cv.step(a, shift_flow(0, 0), True)
    assert np.array_equal(cv.step(b, shift_flow(3, 3), False), b)
    out = cv.step(a, shift_flow(0, 0), True)  # buffer restarted from b, so mostly b
    assert np.abs(out.astype(float) - b).mean() < np.abs(out.astype(float) - a).mean()


def test_regions_and_make_warper_fallback() -> None:
    s = WarpSettings(regions=((1.0, 2.0),))
    assert not s.active(0, 10.0) and s.active(10, 10.0) and not s.active(20, 10.0)
    from moshpit_menagerie.core.hw import HwProfile

    assert isinstance(make_warper((W, H), s, HwProfile(backend="cpu")), CvWarper)


def decoded_frame(video: Path, n: int, w: int, h: int) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"select=eq(n\\,{n}),scale={w}:{h}",
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, np.uint8).astype(int)


def test_flow_warp_end_to_end_on_the_cpu(clip_a: Path, textured_pan: Path, tmp_path: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    recipe = pipeline.build_recipe(
        "flow_warp", clip_a, {"source": str(textured_pan), "regions": ["2:3"]}, 0, codec="ffv1"
    )
    result = pipeline.execute(recipe, tmp_path / "w.mkv")
    info = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries",
         "stream=width,height,nb_read_frames", "-of", "json", str(result.output)],
        capture_output=True, text=True, check=True).stdout)["streams"][0]  # fmt: skip
    assert (info["width"], info["height"], info["nb_read_frames"]) == (320, 240, "100")
    # outside the 2:3 s region (frames 50..74) the clean target plays; inside it is warped
    clean = np.abs(decoded_frame(result.output, 10, 320, 240) - decoded_frame(clip_a, 10, 320, 240))
    warped = np.abs(
        decoded_frame(result.output, 70, 320, 240) - decoded_frame(clip_a, 70, 320, 240)
    )
    assert clean.mean() < 3.0  # only colour-conversion rounding
    assert warped.mean() > 3 * max(clean.mean(), 1.0)
    assert result.recipe.is_file()


@pytest.mark.gpu
def test_flow_warp_on_the_gpu_matches_the_cpu_closely(
    clip_a: Path, textured_pan: Path, tmp_path: Path
) -> None:
    from moshpit_menagerie.core.hw import detect

    if detect().backend != "cuda":
        pytest.skip("no usable CUDA backend")
    outs = {}
    for backend in ("cuda", "cpu"):
        cfg.set_value("gpu_backend", backend)
        recipe = pipeline.build_recipe(
            "flow_warp", clip_a, {"source": str(textured_pan)}, 0, codec="ffv1"
        )
        outs[backend] = pipeline.execute(recipe, tmp_path / f"{backend}.mkv").output
    gpu, cpu = (decoded_frame(outs[b], 60, 320, 240) for b in ("cuda", "cpu"))
    assert np.abs(gpu - cpu).mean() < 3.0
