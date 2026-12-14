"""Portrait phone clips: stored landscape plus a rotation flag, shown (and glitched) portrait."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest

from moshpit_menagerie.core import hw, normalize
from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.core.rawvideo import gpu_can_decode, iter_frames


@pytest.fixture(scope="module")
def phone_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """640x360 frames carrying a 90 degree display rotation (what a phone writes)."""
    base = tmp_path_factory.mktemp("phone")
    raw, out = base / "raw.mp4", base / "phone.mp4"
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=1",
             "-pix_fmt", "yuv420p", str(raw)], check=True)  # fmt: skip
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-display_rotation", "90", "-i", str(raw),
             "-c", "copy", str(out)], check=True)  # fmt: skip
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("ffmpeg cannot write a rotated clip here")
    return out


def test_probe_reports_the_displayed_size(phone_clip: Path, clip_a: Path) -> None:
    info = probe(phone_clip)
    assert (info.width, info.height, info.rotation) == (360, 640, 90)
    assert probe(clip_a).rotation == 0


def test_rotated_clips_never_use_the_gpu_scaler(phone_clip: Path, clip_a: Path) -> None:
    assert not gpu_can_decode(phone_clip) and gpu_can_decode(clip_a)


def test_normalize_keeps_a_portrait_clip_portrait_and_upright(phone_clip: Path) -> None:
    clip = normalize.normalize(phone_clip, proxy=False)
    assert (clip.width, clip.height) == (352, 640)  # portrait, rounded to 16
    cmd = ["ffmpeg", "-v", "error", "-i", str(clip.path), "-frames:v", "1", "-f", "rawvideo",
           "-pix_fmt", "gray", "-"]  # fmt: skip
    got = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.uint8)
    ref_cmd = ["ffmpeg", "-v", "error", "-i", str(phone_clip), "-frames:v", "1", "-vf",
               "scale=352:640", "-f", "rawvideo", "-pix_fmt", "gray", "-"]  # fmt: skip
    ref = np.frombuffer(subprocess.run(ref_cmd, capture_output=True, check=True).stdout, np.uint8)
    assert np.abs(got.astype(int) - ref.astype(int)).mean() < 12  # upright: matches the player


def test_frames_for_analysis_are_portrait_with_a_gpu_profile(phone_clip: Path) -> None:
    frames = list(iter_frames(phone_clip, 180, 320, "gray", profile=hw.detect()))
    assert frames and frames[0].shape == (320, 180)
