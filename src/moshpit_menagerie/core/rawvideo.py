"""Raw video in and out of ffmpeg: decode to numpy frames, encode from numpy frames.

Decode runs on the GPU when the hardware profile allows (NVDEC + ``scale_cuda``, or
VAAPI/QSV), downloads to system memory and converts on the CPU; if that fails before the
first frame we log one warning and decode on the CPU instead.  All processes go through
:mod:`moshpit_menagerie.core.runner`.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.core import hw as hwmod
from moshpit_menagerie.core.hw import HwProfile
from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.core.runner import Cancelled, Process, RunnerError
from moshpit_menagerie.core.tools import Tool, require_tool

log = logging.getLogger("moshpit_menagerie.rawvideo")

CHANNELS = {"gray": 1, "rgb24": 3}


def gpu_can_decode(source: Path) -> bool:
    """Whether the GPU decode/scale path gives correct frames for ``source``.

    ffmpeg only applies a clip's rotation flag (portrait phone footage) in its software
    pipeline; ``scale_cuda``/``scale_vaapi`` would stretch the stored landscape frame to the
    portrait size.  Rotated clips therefore decode on the CPU.
    """
    return probe(source).rotation == 0


def gpu_decode_cmd(
    ffmpeg: Tool,
    source: Path,
    width: int,
    height: int,
    profile: HwProfile,
    pix_fmt: str,
    container: list[str],
) -> list[str | Path]:
    """ffmpeg command: hardware decode + scale, download, convert, write to stdout."""
    base: list[str | Path] = [ffmpeg.path, "-hide_banner", "-nostdin", "-v", "error"]
    w, h = width, height
    if profile.backend == "cuda":
        hwargs = ["-hwaccel", "cuda", "-hwaccel_device", hwmod.nvidia_index(profile)]
        hwargs += ["-hwaccel_output_format", "cuda"]
        scale = f"scale_cuda=w={w}:h={h}:format=nv12"
    else:
        node = hwmod.render_node(profile)
        if node is None:
            raise RunnerError("No DRM render node found for VAAPI/QSV.", [])
        hwargs = ["-hwaccel", profile.backend, "-hwaccel_device", node]
        hwargs += ["-hwaccel_output_format", profile.backend]
        name = "scale_vaapi" if profile.backend == "vaapi" else "scale_qsv"
        scale = f"{name}=w={w}:h={h}:format=nv12"
    vf = f"{scale},hwdownload,format=nv12,format={pix_fmt}"
    return [*base, *hwargs, "-i", source, "-an", "-vf", vf, *container, "pipe:1"]


def cpu_decode_cmd(
    ffmpeg: Tool, source: Path, width: int, height: int, pix_fmt: str, container: list[str]
) -> list[str | Path]:
    """ffmpeg command: software decode + scale, write to stdout."""
    vf = f"scale={width}:{height},format={pix_fmt}"
    base: list[str | Path] = [ffmpeg.path, "-hide_banner", "-nostdin", "-v", "error"]
    return [*base, "-i", source, "-an", "-vf", vf, *container, "pipe:1"]


def iter_frames(
    source: Path,
    width: int,
    height: int,
    pix_fmt: str = "rgb24",
    *,
    profile: HwProfile | None = None,
    cancel: threading.Event | None = None,
) -> Iterator[NDArray[np.uint8]]:
    """Yield the frames of ``source`` scaled to ``width x height`` as uint8 arrays.

    Shape is ``[height, width]`` for ``gray`` and ``[height, width, 3]`` for ``rgb24``.
    Closing the generator early stops ffmpeg.
    """
    ffmpeg = require_tool("ffmpeg")
    container = ["-f", "rawvideo", "-pix_fmt", pix_fmt]
    cpu = cpu_decode_cmd(ffmpeg, source, width, height, pix_fmt, container)
    if profile is not None and profile.backend != "cpu" and gpu_can_decode(source):
        try:
            gpu = gpu_decode_cmd(ffmpeg, source, width, height, profile, pix_fmt, container)
            yield from _read(gpu, width, height, pix_fmt, cancel, fallback_ok=True)
            return
        except _GpuFailed as exc:
            log.warning(
                "GPU decode/scale (%s) failed: %s. Falling back to the CPU.",
                profile.backend,
                str(exc.__cause__ or exc).splitlines()[0],
            )
    yield from _read(cpu, width, height, pix_fmt, cancel, fallback_ok=False)


class _GpuFailed(Exception):
    """The GPU decoder failed before producing a frame."""


def _read(
    cmd: list[str | Path],
    width: int,
    height: int,
    pix_fmt: str,
    cancel: threading.Event | None,
    *,
    fallback_ok: bool,
) -> Iterator[NDArray[np.uint8]]:
    size = width * height * CHANNELS[pix_fmt]
    shape = (height, width) if pix_fmt == "gray" else (height, width, 3)
    produced = 0
    try:
        with Process(cmd, stdout=True, cancel=cancel) as proc:
            while len(chunk := proc.read_exact(size)) == size:
                produced += 1
                yield np.frombuffer(bytearray(chunk), np.uint8).reshape(shape)  # writable copy
    except Cancelled:
        raise
    except RunnerError as exc:
        if fallback_ok and produced == 0:
            raise _GpuFailed(str(exc)) from exc
        raise


def count_probe_frames(source: Path) -> int | None:
    """Frame count from ffprobe metadata when the container has it (else ``None``)."""
    from moshpit_menagerie.core.runner import run

    ffprobe = require_tool("ffprobe")
    result = run(
        [ffprobe.path, "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=nb_frames", "-of", "csv=p=0", source],
        check=False,
    )  # fmt: skip
    text = result.stdout.strip()
    return int(text) if text.isdigit() else None
