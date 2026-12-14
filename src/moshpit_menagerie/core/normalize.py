"""Any input -> a glitch-ready MPEG-4 Part 2 elementary stream.

Why
---
Datamoshing needs a codec where P-frames are cheap to move around and motion
vectors are easy to reach.  MPEG-4 Part 2 via ffgac with ``+nopimb+forcemv`` gives
exactly that: no B-frames, no intra blocks inside P-frames, and an explicit motion
vector in every macroblock.  By default there is a single I-frame (``-g max``);
``gop=N`` inserts one every N frames (needed by the ``melt`` mode, which removes them).

Decode and scale run on the GPU when the hardware profile allows (NVDEC +
``scale_cuda``, or VAAPI/QSV); frames are downloaded to system memory and piped
into ffgac, which encodes on the CPU.  If the GPU path fails we log one warning and
redo the job on the CPU.  Audio is always dropped (``-an``).

Results are cached by content hash, so re-loading a clip is instant.
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from moshpit_menagerie.core import hw as hwmod
from moshpit_menagerie.core.cache import cache_key, cache_path
from moshpit_menagerie.core.hw import HwProfile
from moshpit_menagerie.core.probe import VideoInfo, probe
from moshpit_menagerie.core.rawvideo import gpu_can_decode, gpu_decode_cmd
from moshpit_menagerie.core.runner import (
    Cancelled,
    ProgressCallback,
    RunnerError,
    run,
    run_pipeline,
)
from moshpit_menagerie.core.tools import Tool, find_tool, require_tool

log = logging.getLogger("moshpit_menagerie.normalize")

MB = 16
PROXY_HEIGHT = 480


@dataclass(frozen=True)
class NormalizedClip:
    """A normalized stream on disk plus what we know about it."""

    path: Path
    width: int
    height: int
    fps: Fraction
    gop: int | None
    proxy: bool
    source: Path


def round_to_mb(value: float) -> int:
    """Round to the nearest multiple of 16 (the macroblock size), at least 16."""
    return max(MB, round(value / MB) * MB)


def target_size(info: VideoInfo, proxy: bool) -> tuple[int, int]:
    """Output size: source rounded to the macroblock grid, or a 480p proxy."""
    if proxy and info.height > PROXY_HEIGHT:
        scale = PROXY_HEIGHT / info.height
        return round_to_mb(info.width * scale), round_to_mb(PROXY_HEIGHT)
    return round_to_mb(info.width), round_to_mb(info.height)


def normalize(
    source: Path,
    *,
    proxy: bool = False,
    gop: int | None = None,
    size: tuple[int, int] | None = None,
    profile: HwProfile | None = None,
    ffglitch_dir: str | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> NormalizedClip:
    """Normalize ``source`` (cached).

    Parameters
    ----------
    proxy
        Build the 480p preview version.
    gop
        I-frame interval; ``None`` means a single I-frame at the start.
    size
        Force this ``(width, height)`` (used to match clip B to clip A).
    profile
        Hardware profile; detected when omitted.
    """
    source = source.expanduser().resolve()
    if not source.is_file():
        raise RunnerError(f"Input {source} does not exist. Check the path.", [str(source)])
    info = probe(source)
    width, height = size or target_size(info, proxy)
    profile = profile or hwmod.detect()
    encoder = find_tool("ffgac", ffglitch_dir)
    ffmpeg = require_tool("ffmpeg")
    out = _cache_target(source, info, width, height, gop, encoder or ffmpeg)
    clip = NormalizedClip(out, width, height, info.fps, gop, proxy, source)
    if out.exists():
        log.info("normalize: cache hit %s", out)
        return clip
    with _lock_for(out):  # two threads asking for the same clip normalize it once
        if out.exists():
            return clip
        _build(source, out, clip, profile, encoder, ffmpeg, on_progress, cancel)
    return clip


def cached_path(
    source: Path, *, proxy: bool = False, gop: int | None = None,
    size: tuple[int, int] | None = None, ffglitch_dir: str | None = None,
) -> Path:  # fmt: skip
    """Where the normalized stream for these settings is (or would be) cached."""
    source = source.expanduser().resolve()
    info = probe(source)
    width, height = size or target_size(info, proxy)
    tool = find_tool("ffgac", ffglitch_dir) or require_tool("ffmpeg")
    return _cache_target(source, info, width, height, gop, tool)


def is_cached(source: Path, *, proxy: bool = False, ffglitch_dir: str | None = None) -> bool:
    """Is the default normalization of ``source`` (full size or proxy) already cached?"""
    return cached_path(source, proxy=proxy, ffglitch_dir=ffglitch_dir).exists()


def _cache_target(
    source: Path, info: VideoInfo, width: int, height: int, gop: int | None, tool: Tool
) -> Path:
    params = {"w": width, "h": height, "fps": str(info.fps), "gop": gop, "v": 1}
    return cache_path("normalized", cache_key(source, params, {"encoder": tool.version}), ".m4v")


_LOCKS: dict[Path, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(path, threading.Lock())


def _build(
    source: Path, out: Path, clip: NormalizedClip, profile: HwProfile, encoder: Tool | None,
    ffmpeg: Tool, on_progress: ProgressCallback | None, cancel: threading.Event | None,
) -> None:  # fmt: skip
    if encoder is None:
        log.warning(
            "ffgac was not found, so ffmpeg's stock mpeg4 encoder is used. Its P-frames may "
            "contain intra blocks and fewer motion vectors, so moshes will be weaker. "
            "Run `moshpit-menagerie doctor` and set ffglitch_dir."
        )
    tmp = out.with_name(f"{out.name}.{os.getpid()}.{threading.get_ident()}.part")
    try:
        _encode_with_fallback(source, tmp, clip, profile, encoder, ffmpeg, on_progress, cancel)
        os.replace(tmp, out)  # atomic: a half-written file is never a cache hit
    finally:
        tmp.unlink(missing_ok=True)


def _encode_with_fallback(
    source: Path,
    tmp: Path,
    clip: NormalizedClip,
    profile: HwProfile,
    encoder: Tool | None,
    ffmpeg: Tool,
    on_progress: ProgressCallback | None,
    cancel: threading.Event | None,
) -> None:
    """Try the GPU decode/scale path first, then the CPU path."""
    if profile.backend != "cpu" and gpu_can_decode(source):
        try:
            decode = _gpu_decode_cmd(ffmpeg, source, clip, profile)
            run_pipeline(
                [decode, _encode_cmd(encoder, ffmpeg, "pipe:0", tmp, clip, piped=True)],
                on_progress=on_progress,
                cancel=cancel,
            )
            return
        except Cancelled:
            raise
        except RunnerError as exc:
            log.warning(
                "GPU decode/scale (%s) failed: %s. Falling back to the CPU.",
                profile.backend,
                str(exc).splitlines()[0],
            )
    run(
        _encode_cmd(encoder, ffmpeg, source, tmp, clip, piped=False),
        on_progress=on_progress,
        cancel=cancel,
    )


def _encode_cmd(
    encoder: Tool | None,
    ffmpeg: Tool,
    src: str | Path,
    out: Path,
    clip: NormalizedClip,
    *,
    piped: bool,
) -> list[str | Path]:
    """The MPEG-4 encode: ffgac with forced MVs, or stock ffmpeg as a fallback."""
    gop = str(clip.gop) if clip.gop else None
    cmd: list[str | Path] = [(encoder or ffmpeg).path, "-hide_banner", "-y", "-v", "error"]
    cmd += ["-progress", "pipe:1", "-nostats"]
    if not piped:
        cmd += ["-nostdin"]  # when piped, stdin carries the video
    cmd += ["-f", "nut"] if piped else []
    cmd += ["-i", src, "-an", "-vcodec", "mpeg4", "-qscale:v", "1", "-r", str(clip.fps)]
    cmd += ["-s", f"{clip.width}x{clip.height}"]
    if encoder is not None:
        cmd += ["-mpv_flags", "+nopimb+forcemv", "-fcode", "6"]
        cmd += ["-g", gop or "max", "-sc_threshold", "max"]
    else:
        cmd += ["-bf", "0", "-g", gop or "99999", "-sc_threshold", "0"]
    return [*cmd, "-f", "m4v", out]


def _gpu_decode_cmd(
    ffmpeg: Tool, source: Path, clip: NormalizedClip, profile: HwProfile
) -> list[str | Path]:
    """ffmpeg command: hardware decode + scale, download, emit raw frames on stdout."""
    return gpu_decode_cmd(
        ffmpeg, source, clip.width, clip.height, profile, "yuv420p",
        ["-f", "nut", "-c:v", "rawvideo"],
    )  # fmt: skip
