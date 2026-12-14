"""Cached previews for the GUI (and anything else that wants a quick look).

A preview is the recipe rendered on the 480p proxy at modest quality.  Results are cached
under ``previews/`` keyed by the recipe, the input fingerprint and the tool versions, so
toggling A/B, re-adopting a mutant or undoing an edit costs nothing.  The glitched ``.m4v`` is
kept next to the video so the timeline can show its I/P structure.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.bitstream.assemble import encode_m4v
from moshpit_menagerie.bitstream.m4v import read_stream
from moshpit_menagerie.core import hw as hwmod
from moshpit_menagerie.core import pipeline
from moshpit_menagerie.core.cache import cache_key, cache_path, file_fingerprint
from moshpit_menagerie.core.normalize import normalize
from moshpit_menagerie.core.recipe import Recipe, Step
from moshpit_menagerie.core.runner import ProgressCallback, run
from moshpit_menagerie.core.tools import require_tool
from moshpit_menagerie.render.encode import choose_preset, software_preset

log = logging.getLogger("moshpit_menagerie.preview")

PREVIEW_QUALITY = 26
PREVIEW_VERSION = 2


@dataclass(frozen=True)
class PreviewResult:
    """A rendered (or cached) preview."""

    video: Path
    m4v: Path | None  # None for modes that render video directly (flow_warp)
    seconds: float  # render time; 0.0 for a cache hit
    cached: bool


def quick_recipe(
    input_path: Path, steps: list[Step], seed: int, *, codec: str = "h264", quality: int = 20,
    ffglitch_dir: str | None = None,
) -> Recipe:  # fmt: skip
    """A validated recipe with a fast input fingerprint (for previews, not for archiving)."""
    return pipeline.make_recipe(
        input_path, steps, seed, codec=codec, quality=quality, ffglitch_dir=ffglitch_dir,
        fast_hash=True,
    )  # fmt: skip


def preview_key(recipe: Recipe) -> str:
    """Cache key of a preview: everything that influences its pixels."""
    source = Path(recipe.main_input().path)
    payload = {"toml": recipe.to_toml(), "fp": file_fingerprint(source), "v": PREVIEW_VERSION}
    return cache_key(source, payload, recipe.tools)


def render_preview(
    recipe: Recipe,
    *,
    ffglitch_dir: str | None = None,
    force: bool = False,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> PreviewResult:
    """Render ``recipe`` on the proxy (or return the cached result)."""
    light = replace(recipe, codec="h264", quality=PREVIEW_QUALITY)  # output settings do not matter
    key = preview_key(light)
    video, m4v = cache_path("previews", key, ".mp4"), cache_path("previews", key, ".m4v")
    warp = any(pipeline.step_kind(s) == "warp" for s in recipe.steps)
    if video.exists() and (warp or m4v.exists()) and not force:
        return PreviewResult(video, None if warp else m4v, 0.0, True)
    token = f"{os.getpid()}.{uuid.uuid4().hex[:8]}"
    tmp_video, tmp_m4v = (
        video.with_name(f"{key}.{token}.part.mp4"),
        m4v.with_name(f"{key}.{token}.part.m4v"),
    )
    started = time.perf_counter()
    try:
        pipeline.execute(
            light, tmp_video, proxy=True, ffglitch_dir=ffglitch_dir,
            keep_m4v=None if warp else tmp_m4v, on_progress=on_progress, cancel=cancel,
        )  # fmt: skip
        if not warp:
            os.replace(tmp_m4v, m4v)
        os.replace(tmp_video, video)
    finally:
        for leftover in (tmp_video, tmp_m4v, tmp_video.with_name(tmp_video.stem + ".recipe.toml")):
            leftover.unlink(missing_ok=True)
    return PreviewResult(video, None if warp else m4v, time.perf_counter() - started, False)


def plain_preview(
    source: Path,
    *,
    ffglitch_dir: str | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> tuple[Path, Path]:
    """The unglitched proxy as ``(mp4, normalized m4v)`` (the "A" side of A/B)."""
    clip = normalize(source, proxy=True, ffglitch_dir=ffglitch_dir, on_progress=on_progress,
                     cancel=cancel)  # fmt: skip
    video = cache_path("previews", f"plain-{clip.path.stem}", ".mp4")
    if not video.exists():
        profile = hwmod.detect()
        preset = choose_preset(profile, "h264", PREVIEW_QUALITY)
        fallback = software_preset(profile, "h264", PREVIEW_QUALITY) if preset.is_hardware else None
        tmp = video.with_name(f"{video.stem}.{uuid.uuid4().hex[:8]}.part.mp4")
        try:
            encode_m4v(clip.path, tmp, clip.fps, preset, fallback=fallback,
                       on_progress=on_progress, cancel=cancel)  # fmt: skip
            os.replace(tmp, video)
        finally:
            tmp.unlink(missing_ok=True)
    return video, clip.path


def frame_types(m4v: Path) -> NDArray[np.uint8]:
    """``vop_coding_type`` of every frame of ``m4v`` (0 = I, 1 = P, 2 = B, 3 = S)."""
    return np.array([int(f.type) for f in read_stream(m4v).frames], dtype=np.uint8)


def thumbnail(source: Path, width: int = 160) -> Path:
    """A PNG thumbnail taken 10 % into ``source`` (cached)."""
    from moshpit_menagerie.core.probe import probe

    out = cache_path("thumbs", cache_key(source, {"w": width, "v": 1}, {}), ".png")
    if out.exists():
        return out
    ffmpeg = require_tool("ffmpeg")
    at = max(probe(source).duration * 0.1, 0.0)
    tmp = out.with_name(f"{out.stem}.{uuid.uuid4().hex[:8]}.part.png")
    try:
        cmd: list[str | Path] = [ffmpeg.path, "-hide_banner", "-nostdin", "-y", "-v", "error"]
        cmd += ["-ss", f"{at:.3f}", "-i", source, "-frames:v", "1"]
        run([*cmd, "-vf", f"scale={width}:-2", "-update", "1", tmp])
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out
