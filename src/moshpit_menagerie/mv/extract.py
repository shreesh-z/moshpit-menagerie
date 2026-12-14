"""Extract motion fields from videos (codec vectors or optical flow), cached; debug overlays."""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from moshpit_menagerie.core import hw as hwmod
from moshpit_menagerie.core.cache import cache_key, cache_path
from moshpit_menagerie.core.hw import HwProfile
from moshpit_menagerie.core.normalize import normalize
from moshpit_menagerie.core.runner import ProgressCallback, run
from moshpit_menagerie.core.tools import require_tool
from moshpit_menagerie.mv import flow as flowmod
from moshpit_menagerie.mv.ffedit_io import BackendName, Job, export_field
from moshpit_menagerie.mv.field import MotionField
from moshpit_menagerie.mv.store import load_field, save_field

log = logging.getLogger("moshpit_menagerie.extract")


def extract_codec_field(
    source: Path,
    *,
    proxy: bool = False,
    size: tuple[int, int] | None = None,
    profile: HwProfile | None = None,
    backend: BackendName = "auto",
    job: Job = Job(),  # noqa: B008 (frozen dataclass: safe default)
) -> MotionField:
    """Normalize ``source`` and read the motion vectors the MPEG-4 encoder chose (cached)."""
    profile = profile or hwmod.detect()
    clip = normalize(
        source, proxy=proxy, size=size, profile=profile, ffglitch_dir=job.ffglitch_dir,
        on_progress=job.on_progress, cancel=job.cancel,
    )  # fmt: skip
    versions = {"ffedit": require_tool("ffedit", job.ffglitch_dir).version}
    key = cache_key(clip.path, {"kind": "codec", "v": 1}, versions)
    path = cache_path("fields", key, ".npz")
    if path.exists():
        return load_field(path)[0]
    field = export_field(clip.path, backend=backend, job=job)
    save_field(path, field, {"source": str(source), "method": "codec"})
    return field


def extract_flow_field(
    source: Path,
    *,
    target_size: tuple[int, int] | None = None,
    flow_backend: str = "auto",
    allow_download: bool = False,
    profile: HwProfile | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> MotionField:
    """Optical-flow motion field of ``source`` (cached per source, size and backend)."""
    params = {"kind": "flow", "size": target_size, "backend": flow_backend, "v": 1}
    key = cache_key(source, params, {"flow": "farneback-4.x"})
    path = cache_path("fields", key, ".npz")
    if path.exists():
        return load_field(path)[0]
    field = flowmod.flow_field(
        source, target_size=target_size, backend=flow_backend, allow_download=allow_download,
        profile=profile, on_progress=on_progress, cancel=cancel,
    )  # fmt: skip
    save_field(path, field, {"source": str(source), "method": "flow", "backend": flow_backend})
    return field


def load_source_field(
    source: Path,
    *,
    proxy: bool,
    job: Job,
    profile: HwProfile | None = None,
    backend: BackendName = "auto",
) -> MotionField:
    """A field from ``source``: a saved ``.npz``, or a video whose codec vectors are extracted."""
    if source.suffix == ".npz":
        return load_field(source)[0]
    return extract_codec_field(source, proxy=proxy, profile=profile, backend=backend, job=job)


def render_overlay(
    m4v: Path,
    output: Path,
    *,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> None:
    """Draw the motion vectors on the decoded video (ffmpeg ``codecview``).

    Forward vectors of P-frames are drawn as arrows; this needs the decoder's
    ``+export_mvs`` flag, which is why we decode the normalized stream rather than the
    original container.
    """
    ffmpeg = require_tool("ffmpeg")
    cmd: list[str | Path] = [
        ffmpeg.path, "-hide_banner", "-nostdin", "-y", "-v", "error", "-progress", "pipe:1",
        "-nostats", "-flags2", "+export_mvs", "-i", m4v, "-an",
        "-vf", "codecview=mv=pf", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", output,
    ]  # fmt: skip
    run(cmd, on_progress=on_progress, cancel=cancel)
