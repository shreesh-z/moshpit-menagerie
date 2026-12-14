"""Frames -> ``.m4v`` -> final video file.

The glitched elementary stream is written to a temporary ``.m4v`` and handed to
ffmpeg, which decodes it (this is where the "mosh" becomes visible pixels) and
encodes with the preset from :mod:`moshpit_menagerie.render.encode`.

``-fflags +genpts -r FPS`` is needed because a raw ``.m4v`` carries no timestamps
and edited streams (duplicated or dropped frames) would otherwise confuse the muxer.
"""

from __future__ import annotations

import logging
import tempfile
import threading
from fractions import Fraction
from pathlib import Path

from moshpit_menagerie.bitstream.m4v import Frame, write_stream
from moshpit_menagerie.core.runner import Cancelled, ProgressCallback, RunnerError, run
from moshpit_menagerie.core.tools import require_tool
from moshpit_menagerie.render.encode import Preset

log = logging.getLogger("moshpit_menagerie.assemble")


def assemble(
    header: bytes,
    frames: list[Frame],
    output: Path,
    fps: Fraction,
    preset: Preset,
    *,
    fallback: Preset | None = None,
    keep_m4v: Path | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> Preset:
    """Write ``frames`` to a temporary ``.m4v`` and encode it to ``output``.

    ``keep_m4v`` keeps the intermediate ``.m4v`` at that path.  See :func:`encode_m4v`
    for the other parameters and the return value.
    """
    with tempfile.TemporaryDirectory(prefix="moshpit-") as tmp:
        m4v = keep_m4v or Path(tmp) / "glitched.m4v"
        write_stream(m4v, header, frames)
        return encode_m4v(
            m4v, output, fps, preset, fallback=fallback, on_progress=on_progress, cancel=cancel
        )


def encode_m4v(
    m4v: Path,
    output: Path,
    fps: Fraction,
    preset: Preset,
    *,
    fallback: Preset | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> Preset:
    """Encode a (glitched) ``.m4v`` to ``output``.

    Parameters
    ----------
    fallback
        Software preset to retry with if a hardware encode fails.  A single
        warning is logged when that happens.

    Returns
    -------
    Preset
        The preset that actually produced the file.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        _encode(m4v, output, fps, preset, on_progress, cancel)
        return preset
    except Cancelled:
        raise
    except RunnerError as exc:
        if fallback is None or not preset.is_hardware:
            raise
        log.warning(
            "Hardware encode with %s failed (%s). Falling back to %s on the CPU.",
            preset.name,
            str(exc).splitlines()[0],
            fallback.name,
        )
        _encode(m4v, output, fps, fallback, on_progress, cancel)
        return fallback


def _encode(
    m4v: Path,
    output: Path,
    fps: Fraction,
    preset: Preset,
    on_progress: ProgressCallback | None,
    cancel: threading.Event | None,
) -> None:
    ffmpeg = require_tool("ffmpeg")
    cmd: list[str | Path] = [
        ffmpeg.path, "-hide_banner", "-nostdin", "-y", "-v", "error",
        "-progress", "pipe:1", "-nostats",
        "-fflags", "+genpts", "-r", str(fps), *preset.input_args,
        "-i", m4v, *preset.output_args(), output,
    ]  # fmt: skip
    run(cmd, on_progress=on_progress, cancel=cancel)
