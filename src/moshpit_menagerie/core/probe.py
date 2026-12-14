"""ffprobe wrapper: ``probe(path)`` -> :class:`VideoInfo`."""

from __future__ import annotations

import json
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from moshpit_menagerie.core.runner import RunnerError, run
from moshpit_menagerie.core.tools import require_tool


@dataclass(frozen=True)
class VideoInfo:
    """The facts about a video stream that the rest of the toolkit needs."""

    path: Path
    width: int
    height: int
    fps: Fraction
    duration: float  # seconds; 0.0 when unknown
    codec: str
    pix_fmt: str
    rotation: int = 0  # 0/90/180/270; width and height already include it


def probe(path: Path) -> VideoInfo:
    """Probe the first video stream of ``path``.

    Raises
    ------
    RunnerError
        If ffprobe fails or the file has no video stream.
    """
    ffprobe = require_tool("ffprobe")
    result = run(
        [ffprobe.path, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=codec_name,width,height,avg_frame_rate,r_frame_rate,pix_fmt",
         "-show_entries", "stream_side_data=rotation:stream_tags=rotate:format=duration",
         "-of", "json", path]
    )  # fmt: skip
    data = json.loads(result.stdout)
    streams = data.get("streams") or []
    if not streams:
        raise RunnerError(f"{path} has no video stream.", ["ffprobe", str(path)])
    s = streams[0]
    rotation = _rotation(s)
    width, height = int(s["width"]), int(s["height"])
    if rotation in (90, 270):  # phone footage: stored landscape, shown portrait
        width, height = height, width
    return VideoInfo(
        path=path,
        width=width,
        height=height,
        fps=_fps(s),
        duration=float(data.get("format", {}).get("duration") or 0.0),
        codec=str(s.get("codec_name", "unknown")),
        pix_fmt=str(s.get("pix_fmt", "unknown")),
        rotation=rotation,
    )


def _rotation(stream: dict[str, Any]) -> int:
    """Display rotation in degrees (0, 90, 180 or 270) from the display matrix or ``rotate`` tag.

    ffmpeg applies this rotation when it decodes, so every size computed from the stored
    ``width``/``height`` would otherwise be the wrong way round for a portrait phone clip.
    """
    values: list[Any] = [d.get("rotation") for d in stream.get("side_data_list") or []]
    values.append((stream.get("tags") or {}).get("rotate"))
    for raw in values:
        if raw is None:
            continue
        try:
            return int(round(float(raw))) % 360 // 90 * 90
        except ValueError:
            continue
    return 0


def _fps(stream: dict[str, str]) -> Fraction:
    """Prefer the average frame rate; fall back to r_frame_rate, then 25."""
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = stream.get(key, "0/0")
        try:
            fps = Fraction(raw)
        except (ZeroDivisionError, ValueError):
            continue
        if fps > 0:
            return fps
    return Fraction(25)
