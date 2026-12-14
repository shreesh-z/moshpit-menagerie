"""End-to-end renders on generated media."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from moshpit_menagerie.bitstream.m4v import FrameType, read_stream
from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core import pipeline
from moshpit_menagerie.core.normalize import normalize
from moshpit_menagerie.core.recipe import Recipe


def frame_count(video: Path) -> int:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries",
         "stream=nb_read_frames", "-of", "json", str(video)],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return int(json.loads(out)["streams"][0]["nb_read_frames"])


def test_normalize_without_ffgac_uses_ffmpeg_fallback(
    clip_a: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cfg.set_value("gpu_backend", "cpu")
    clip = normalize(clip_a)  # isolated config has no ffglitch_dir -> stock ffmpeg
    assert (clip.width, clip.height) == (320, 240)
    assert "ffgac was not found" in caplog.text
    types = [f.type for f in read_stream(clip.path).frames]
    assert types[0] == FrameType.I and set(types[1:]) == {FrameType.P}


def test_normalize_is_cached(clip_a: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    first = normalize(clip_a)
    stat = first.path.stat()  # a cache hit only touches the file (LRU), it is not rewritten
    again = normalize(clip_a).path.stat()
    assert (again.st_ino, again.st_size) == (stat.st_ino, stat.st_size)


def test_proxy_size_is_macroblock_aligned(tmp_path: Path) -> None:
    from fractions import Fraction

    from moshpit_menagerie.core.normalize import round_to_mb, target_size
    from moshpit_menagerie.core.probe import VideoInfo

    info = VideoInfo(tmp_path, 1920, 1080, Fraction(30), 1.0, "h264", "yuv420p")
    assert target_size(info, proxy=True) == (848, 480)
    assert target_size(info, proxy=False) == (1920, 1088)
    assert round_to_mb(7) == 16


@pytest.mark.ffglitch
def test_normalize_with_ffgac(clip_a: Path, ffglitch_dir: str) -> None:
    cfg.set_value("gpu_backend", "cpu")
    clip = normalize(clip_a, gop=10, ffglitch_dir=ffglitch_dir)
    stream = read_stream(clip.path)
    types = [f.type for f in stream.frames]
    assert [i for i, t in enumerate(types) if t == FrameType.I] == list(range(0, 100, 10))
    assert stream.join() == clip.path.read_bytes()  # split/join is lossless on real ffgac output


def test_cpu_render_writes_video_and_recipe(clip_a: Path, tmp_path: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    recipe = pipeline.build_recipe("bloom", clip_a, {"repeats": 10}, seed=1)
    result = pipeline.execute(recipe, tmp_path / "out.mp4")
    assert frame_count(result.output) == 110
    saved = Recipe.load(result.recipe)
    assert saved.steps[0].mode == "bloom" and saved.inputs[0].sha256 == recipe.inputs[0].sha256
    # re-running the saved recipe reproduces the same frame count
    again = pipeline.execute(saved, tmp_path / "again.mp4")
    assert frame_count(again.output) == 110


def test_audio_is_never_in_the_output(clip_a: Path, tmp_path: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    result = pipeline.execute(pipeline.build_recipe("pulse", clip_a, {}, 0), tmp_path / "o.mp4")
    streams = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
         str(result.output)], capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    assert streams == ["video"]


def test_same_seed_gives_identical_bitstream(clip_a: Path, tmp_path: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    outputs = []
    for name, seed in (("one", 5), ("two", 5), ("three", 6)):
        recipe = pipeline.build_recipe("stutter", clip_a, {"window": 5}, seed)
        keep = tmp_path / f"{name}.m4v"
        pipeline.execute(recipe, tmp_path / f"{name}.mp4", keep_m4v=keep)
        outputs.append(keep.read_bytes())
    assert outputs[0] == outputs[1] and outputs[0] != outputs[2]


def test_cross_mosh_end_to_end(clip_a: Path, clip_b: Path, tmp_path: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    recipe = pipeline.build_recipe("cross_mosh", clip_a, {"clip_b": str(clip_b)}, 0, codec="ffv1")
    result = pipeline.execute(recipe, tmp_path / "x.mkv")
    assert frame_count(result.output) == 100
    assert [i.role for i in recipe.inputs] == ["input", "clip_b"]


@pytest.mark.gpu
def test_gpu_normalize_matches_cpu_bytes(clip_a: Path, ffglitch_dir: str) -> None:
    from moshpit_menagerie.core import hw

    if hw.detect().backend != "cuda":
        pytest.skip("no usable CUDA backend")
    cfg.set_value("gpu_backend", "cuda")
    gpu = normalize(clip_a, ffglitch_dir=ffglitch_dir).path.read_bytes()
    cfg.set_value("gpu_backend", "cpu")
    # different config => different cache key? no: backend is not part of the key, so clear first
    from moshpit_menagerie.core.cache import clear_cache

    clear_cache()
    cpu = normalize(clip_a, ffglitch_dir=ffglitch_dir).path.read_bytes()
    assert np.array_equal(np.frombuffer(gpu, np.uint8), np.frombuffer(cpu, np.uint8))
