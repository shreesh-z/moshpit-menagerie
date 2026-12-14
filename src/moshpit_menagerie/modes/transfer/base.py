"""Transfer modes: motion taken from another video, applied to the target.

Unlike classic modes (bitstream frames) and vector modes (per-frame functions), a transfer
mode needs *two* clips: the **target** B (normalized, edited through ffedit) and a **source**
A whose motion is borrowed.  :meth:`TransferMode.apply_stream` therefore works on whole
files; the pipeline calls it between ``.m4v`` stages.

``WarpMode`` is the odd one out: ``flow_warp`` has no MPEG-4 stage at all and renders the final
video directly, so the pipeline treats it as a terminal render.
"""

from __future__ import annotations

import threading
from abc import abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.core.hw import HwProfile
from moshpit_menagerie.core.runner import ProgressCallback
from moshpit_menagerie.modes.base import Choice, Doc, FilePath, Mode, ModeParams, Range
from moshpit_menagerie.mv.ffedit_io import BackendName, Job
from moshpit_menagerie.mv.field import MotionField

TIME_MODES = ("stretch", "loop", "pingpong")
FLOW_BACKENDS = ("auto", "nvof", "cuda_farneback", "raft", "farneback")


@dataclass
class TransferContext:
    """Everything a transfer mode needs besides its params."""

    job: Job
    profile: HwProfile
    proxy: bool = False
    backend: BackendName = "auto"
    fps: float = 25.0
    seed: int = 0
    on_progress: ProgressCallback | None = None
    cancel: threading.Event | None = None
    extra: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class TransferParams(ModeParams):
    """Parameters shared by all field-transfer modes."""

    source: Annotated[
        str, FilePath(), Doc("Video (or saved .npz motion field) whose motion is borrowed.")
    ] = ""
    weight: Annotated[
        float, Range(0.0, 1.0), Doc("0 = keep the target's motion, 1 = source only.")
    ] = 1.0
    gain: Annotated[float, Range(0.0, 4.0), Doc("Multiplier applied to the source motion.")] = 1.0
    time_mode: Annotated[
        str, Choice(TIME_MODES), Doc("How the source is fitted to the target's length.")
    ] = "stretch"
    mask_x0: Annotated[
        float, Range(0.0, 1.0), Doc("Left edge of the affected area (fraction of width).")
    ] = 0.0
    mask_y0: Annotated[float, Range(0.0, 1.0), Doc("Top edge of the affected area.")] = 0.0
    mask_x1: Annotated[float, Range(0.0, 1.0), Doc("Right edge of the affected area.")] = 1.0
    mask_y1: Annotated[float, Range(0.0, 1.0), Doc("Bottom edge of the affected area.")] = 1.0


class TransferMode(Mode):
    """A mode that rewrites a normalized ``.m4v`` using motion from a second clip."""

    category = "transfer"

    @abstractmethod
    def apply_stream(
        self, m4v_in: Path, m4v_out: Path, params: ModeParams, ctx: TransferContext
    ) -> None:
        """Write ``m4v_out`` = ``m4v_in`` with borrowed motion."""


class WarpMode(Mode):
    """A terminal mode that renders the final video itself (no MPEG-4 stage)."""

    category = "transfer"

    @abstractmethod
    def render(
        self,
        target: Path,
        output: Path,
        params: ModeParams,
        ctx: TransferContext,
        codec: str,
        quality: int,
    ) -> str:
        """Render ``target`` warped by the source's flow to ``output``; return the encoder name."""


def spatial_weights(grid: tuple[int, int], p: TransferParams) -> NDArray[np.float32]:
    """``[rows, cols]`` 0/1 map of the rectangle ``mask_*`` (fractions of the frame)."""
    rows, cols = grid
    ys = (np.arange(rows) + 0.5) / rows
    xs = (np.arange(cols) + 0.5) / cols
    inside_y = (ys >= p.mask_y0) & (ys <= p.mask_y1)
    inside_x = (xs >= p.mask_x0) & (xs <= p.mask_x1)
    return np.asarray(inside_y[:, None] & inside_x[None, :], dtype=np.float32)


def transfer_fields(target: MotionField, source: MotionField, p: TransferParams) -> MotionField:
    """``mv' = (1 - w) * mv_target + w * gain * mv_source`` with the source fitted to the target.

    The source is resampled to the target's macroblock grid (bilinear) and length
    (``time_mode``); ``w`` is ``weight`` inside the spatial rectangle and the time regions,
    0 elsewhere.  Only macroblocks that have a vector in the target change.
    """
    fitted = source.resample_space(*target.grid).resample_time(
        target.n_frames,
        p.time_mode,  # type: ignore[arg-type]
    )
    fitted = fitted.gain(p.gain)
    weights = np.broadcast_to(
        spatial_weights(target.grid, p)[None] * p.weight, target.vectors.shape[:3]
    ).copy()
    if p.regions:
        times = np.arange(target.n_frames) / target.fps
        active = np.zeros(target.n_frames, dtype=bool)
        for start, end in p.regions:
            active |= (times >= start) & (times < end)
        weights *= active[:, None, None]
    return target.blend(fitted, weights)
