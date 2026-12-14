"""Flow-warp renderer: push the target's picture around with another clip's motion.

How it works
------------
For every output frame we take the previous output (the *buffer*), displace it along the
source clip's optical flow, and blend a little of the new target frame back in::

    warped = sample(buffer, p + strength * flow(p))
    buffer = feedback * warped + (1 - feedback) * target_frame
    buffer *= 1 - decay
    output = mix * buffer + (1 - mix) * target_frame

This is the frame-level cousin of datamoshing (pixels carried along by motion vectors), done at
full resolution with no codec in the loop: a synthetic, fast, high-quality mosh.

Frames stream through ffmpeg rawvideo pipes (target in, source in, result out).  The warp runs
on the GPU with ``torch.nn.functional.grid_sample`` when torch has CUDA and the hardware
profile allows it, otherwise on the CPU with OpenCV ``remap``.  The source is looped if it is
shorter than the target.
"""

from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod
from collections.abc import Generator
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.core.hw import HwProfile
from moshpit_menagerie.core.rawvideo import iter_frames
from moshpit_menagerie.core.runner import Cancelled, Process, ProgressCallback, RunnerError
from moshpit_menagerie.core.tools import require_tool
from moshpit_menagerie.mv.flow import FlowEstimator, make_estimator, work_size
from moshpit_menagerie.render.encode import Preset

log = logging.getLogger("moshpit_menagerie.warp")

Frame = NDArray[np.uint8]
Flow = NDArray[np.float32]
PADDING = ("border", "reflection", "zeros")
_CV_BORDER = {
    "border": cv2.BORDER_REPLICATE,
    "reflection": cv2.BORDER_REFLECT,
    "zeros": cv2.BORDER_CONSTANT,
}


@dataclass(frozen=True)
class WarpSettings:
    """How the buffer is advected and blended (see the module docstring)."""

    strength: float = 1.0
    feedback: float = 0.9
    decay: float = 0.0
    mix: float = 1.0
    padding: str = "border"
    regions: tuple[tuple[float, float], ...] = ()
    flow_backend: str = "auto"
    allow_download: bool = False

    def active(self, t: int, fps: float) -> bool:
        """Is frame ``t`` inside the regions (always, if there are none)?"""
        if not self.regions:
            return True
        return any(start <= t / fps < end for start, end in self.regions)


# ------------------------------------------------------------------------- warpers


class Warper(ABC):
    """Keeps the feedback buffer and produces output frames."""

    @abstractmethod
    def step(self, frame: Frame, flow: Flow, active: bool) -> Frame:
        """Advance one frame; ``flow`` is at the source's working resolution."""


class CvWarper(Warper):
    """CPU warper using ``cv2.remap``."""

    def __init__(self, size: tuple[int, int], s: WarpSettings) -> None:
        self.s = s
        self.w, self.h = size
        self.buf: NDArray[np.float32] | None = None
        ys, xs = np.mgrid[0 : self.h, 0 : self.w].astype(np.float32)
        self._xs, self._ys = xs, ys

    def step(self, frame: Frame, flow: Flow, active: bool) -> Frame:
        s = self.s
        current = frame.astype(np.float32)
        if not active or self.buf is None:
            self.buf = current
            return frame
        fh, fw = flow.shape[:2]
        big = cv2.resize(flow, (self.w, self.h), interpolation=cv2.INTER_LINEAR)
        map_x = self._xs + big[..., 0] * (self.w / fw) * s.strength
        map_y = self._ys + big[..., 1] * (self.h / fh) * s.strength
        warped = cv2.remap(self.buf, map_x, map_y, cv2.INTER_LINEAR,
                           borderMode=_CV_BORDER[s.padding])  # fmt: skip
        buf = np.asarray(
            (s.feedback * warped + (1 - s.feedback) * current) * (1 - s.decay), dtype=np.float32
        )
        self.buf = buf
        out = s.mix * buf + (1 - s.mix) * current
        return np.asarray(np.clip(out, 0, 255), dtype=np.uint8)


class TorchWarper(Warper):
    """GPU warper using ``torch.nn.functional.grid_sample``."""

    def __init__(self, size: tuple[int, int], s: WarpSettings, device: str = "cuda") -> None:
        import torch

        self.torch = torch
        self.s = s
        self.w, self.h = size
        self.device = device
        self.buf: Any = None
        ys, xs = torch.meshgrid(
            torch.arange(self.h, device=device, dtype=torch.float32),
            torch.arange(self.w, device=device, dtype=torch.float32),
            indexing="ij",
        )
        self._xs, self._ys = xs, ys

    def step(self, frame: Frame, flow: Flow, active: bool) -> Frame:
        torch = self.torch
        F = torch.nn.functional
        s = self.s
        current = torch.from_numpy(frame).to(self.device, torch.float32).permute(2, 0, 1)[None]
        if not active or self.buf is None:
            self.buf = current
            return frame
        fh, fw = flow.shape[:2]
        flow_t = torch.from_numpy(flow).to(self.device).permute(2, 0, 1)[None]
        flow_t = F.interpolate(flow_t, size=(self.h, self.w), mode="bilinear", align_corners=False)
        gx = 2 * (self._xs + flow_t[0, 0] * (self.w / fw) * s.strength + 0.5) / self.w - 1
        gy = 2 * (self._ys + flow_t[0, 1] * (self.h / fh) * s.strength + 0.5) / self.h - 1
        grid = torch.stack([gx, gy], dim=-1)[None]
        warped = F.grid_sample(self.buf, grid, mode="bilinear", padding_mode=s.padding,
                               align_corners=False)  # fmt: skip
        self.buf = (s.feedback * warped + (1 - s.feedback) * current) * (1 - s.decay)
        out = s.mix * self.buf + (1 - s.mix) * current
        result = out.clamp(0, 255).round().to(torch.uint8)[0].permute(1, 2, 0).contiguous()
        return np.asarray(result.cpu().numpy(), dtype=np.uint8)


def make_warper(size: tuple[int, int], s: WarpSettings, profile: HwProfile) -> Warper:
    """Torch/CUDA warper when possible, else the OpenCV CPU one (one warning on fallback)."""
    if profile.backend == "cuda":
        try:
            import torch

            if torch.cuda.is_available():
                return TorchWarper(size, s)
            reason = "torch has no CUDA device"
        except Exception as exc:  # noqa: BLE001 - any import/CUDA failure means "use the CPU"
            reason = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        log.warning("GPU warp unavailable (%s). Using the CPU (OpenCV remap).", reason)
    return CvWarper(size, s)


# --------------------------------------------------------------------------- render


def _looping_frames(
    source: Path, width: int, height: int, profile: HwProfile, cancel: threading.Event | None
) -> Generator[tuple[Frame, bool], None, None]:
    """Source frames forever; the flag marks the first frame of each pass (no flow there)."""
    while True:
        first = True
        for frame in iter_frames(source, width, height, "rgb24", profile=profile, cancel=cancel):
            yield frame, first
            first = False
        if first:
            raise RunnerError(f"{source} produced no frames.", ["ffmpeg"])


def _writer_cmd(
    size: tuple[int, int], fps: Fraction, preset: Preset, output: Path
) -> list[str | Path]:
    ffmpeg = require_tool("ffmpeg")
    cmd: list[str | Path] = [
        ffmpeg.path, "-hide_banner", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{size[0]}x{size[1]}", "-r", str(fps), *preset.input_args, "-i", "pipe:0",
        *preset.output_args(), output,
    ]  # fmt: skip
    return cmd


def _render_once(
    target: Path, source: Path, output: Path, s: WarpSettings, size: tuple[int, int],
    fps: Fraction, preset: Preset, profile: HwProfile, source_size: tuple[int, int],
    on_progress: ProgressCallback | None, cancel: threading.Event | None,
) -> None:  # fmt: skip
    w, h = size
    ww, wh = work_size(*source_size)
    estimator: FlowEstimator = make_estimator(s.flow_backend, (ww, wh), s.allow_download)
    warper = make_warper(size, s, profile)
    a_frames = _looping_frames(source, ww, wh, profile, cancel)
    prev: Frame | None = None
    zero = np.zeros((wh, ww, 2), dtype=np.float32)
    with Process(_writer_cmd(size, fps, preset, output), stdin=True, cancel=cancel) as writer:
        for t, frame in enumerate(
            iter_frames(target, w, h, "rgb24", profile=profile, cancel=cancel)
        ):
            a, restart = next(a_frames)
            flow = zero if (prev is None or restart) else estimator.estimate(prev, a)
            prev = a
            writer.write(warper.step(frame, flow, s.active(t, float(fps))).tobytes())
            if on_progress is not None:
                on_progress({"frame": str(t + 1), "speed": estimator.name, "progress": "continue"})
        a_frames.close()


def render_warp(
    target: Path,
    source: Path,
    output: Path,
    s: WarpSettings,
    *,
    size: tuple[int, int],
    source_size: tuple[int, int],
    fps: Fraction,
    preset: Preset,
    fallback: Preset | None,
    profile: HwProfile,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> Preset:
    """Render ``target`` warped by ``source``'s flow to ``output``; returns the preset used.

    If a hardware encode fails, the render is repeated once with ``fallback`` (one warning).
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    args = (target, source, output, s, size, fps)
    try:
        _render_once(*args, preset, profile, source_size, on_progress, cancel)
        return preset
    except Cancelled:
        raise
    except RunnerError as exc:
        if fallback is None or not preset.is_hardware:
            raise
        log.warning(
            "Hardware encode with %s failed (%s). Falling back to %s on the CPU.",
            preset.name, str(exc).splitlines()[0], fallback.name,
        )  # fmt: skip
        _render_once(*args, fallback, profile, source_size, on_progress, cancel)
        return fallback
