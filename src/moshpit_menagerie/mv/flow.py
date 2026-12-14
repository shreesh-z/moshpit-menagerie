"""Dense optical flow from any video -> a :class:`MotionField` MPEG-4 could have produced.

Convention
----------
An MPEG-4 vector at macroblock ``p`` of frame ``t`` says "copy the pixels from ``p + v`` in the
previous frame".  So we need the *backward* flow from frame ``t`` to frame ``t-1``:
``I_t(p) ~ I_(t-1)(p + flow(p))``.  Every estimator here returns exactly that, so a flow pair
is computed as ``estimate(prev, cur)`` = flow from ``cur`` to ``prev``.  Verified against vectors
exported from a real ffgac stream (``tests/test_flow.py``).

Backends (``auto`` tries them in this order and uses the first that works)
-----------------------------------------------------------------------------
``nvof``            OpenCV CUDA NVIDIA Optical Flow 2.0 (Turing+).  Needs OpenCV built with CUDA.
``cuda_farneback``  OpenCV CUDA Farneback.  Needs OpenCV built with CUDA.
``raft``            torch + torchvision RAFT on CUDA.  Only if its weights are already cached or
                    the caller opted in to the download (``allow_download``).
``farneback``       OpenCV CPU Farneback.  Always available; what Intel/no-GPU machines use.

The CUDA OpenCV backends are written against the OpenCV API but could not be run on the
development machine (its OpenCV has no CUDA); a failure falls back to the next backend with
one warning.

Conversion to vectors
---------------------
Flow is computed on a downscaled copy, average-pooled to the 16x16 macroblock grid of the
*target* resolution, rescaled to target pixels and multiplied by 2 (MPEG-4 vectors are half-pel).
"""

from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.core import hw as hwmod
from moshpit_menagerie.core.hw import HwProfile
from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.core.rawvideo import iter_frames
from moshpit_menagerie.core.runner import Cancelled, ProgressCallback
from moshpit_menagerie.mv.field import HALF_PEL, MotionField, fcode_range, to_int16

log = logging.getLogger("moshpit_menagerie.flow")

_cv: Any = cv2  # CUDA classes are missing from the OpenCV type stubs
Image = NDArray[np.uint8]
Flow = NDArray[np.float32]
BACKENDS = ("auto", "nvof", "cuda_farneback", "raft", "farneback")
AUTO_ORDER = ("nvof", "cuda_farneback", "raft", "farneback")
WORK_HEIGHT = 288  # flow is computed at about this height (multiple of 8)
DEFAULT_FCODE = 6


class FlowUnavailable(RuntimeError):
    """A backend cannot be used on this machine (the message says why)."""


class FlowEstimator(ABC):
    """Backward optical flow between two frames."""

    name: str
    pix_fmt = "gray"  # what :meth:`estimate` wants: "gray" or "rgb24"

    @abstractmethod
    def estimate(self, prev: Image, cur: Image) -> Flow:
        """Flow ``[H, W, 2]`` in pixels from ``cur`` to ``prev`` (see the module docstring)."""


# ------------------------------------------------------------------------ backends


class FarnebackCpu(FlowEstimator):
    name = "farneback"

    def estimate(self, prev: Image, cur: Image) -> Flow:
        empty = np.zeros((*cur.shape[:2], 2), dtype=np.float32)
        flow = cv2.calcOpticalFlowFarneback(cur, prev, empty, 0.5, 4, 21, 3, 5, 1.1, 0)
        return np.asarray(flow, dtype=np.float32)


class FarnebackCuda(FlowEstimator):
    name = "cuda_farneback"

    def __init__(self) -> None:
        if not hasattr(cv2, "cuda") or cv2.cuda.getCudaEnabledDeviceCount() == 0:
            raise FlowUnavailable("OpenCV was built without CUDA (or no CUDA device)")
        self._farneback = _cv.cuda_FarnebackOpticalFlow.create(4, 0.5, False, 21, 10, 5, 1.1, 0)

    def estimate(self, prev: Image, cur: Image) -> Flow:
        a, b = _cv.cuda_GpuMat(), _cv.cuda_GpuMat()
        a.upload(cur)
        b.upload(prev)
        return np.asarray(self._farneback.calc(a, b, None).download(), dtype=np.float32)


class Nvof(FlowEstimator):
    name = "nvof"

    def __init__(self, size: tuple[int, int]) -> None:
        if not hasattr(cv2, "cuda") or not hasattr(cv2.cuda, "NvidiaOpticalFlow_2_0"):
            raise FlowUnavailable("OpenCV was built without NVIDIA Optical Flow support")
        if cv2.cuda.getCudaEnabledDeviceCount() == 0:
            raise FlowUnavailable("no CUDA device")
        self._size = size
        self._nvof = cv2.cuda.NvidiaOpticalFlow_2_0.create(
            size, cv2.cuda.NvidiaOpticalFlow_2_0.NV_OF_PERF_LEVEL_SLOW, 1, 1, False, False, False, 0
        )

    def estimate(self, prev: Image, cur: Image) -> Flow:
        raw = self._nvof.calc(cur, prev, None)  # S10.5 fixed point, CV_16SC2
        flow = self._nvof.convertToFloat(raw[0] if isinstance(raw, tuple) else raw, None)
        out = np.asarray(flow, dtype=np.float32)
        if out.shape[:2] == self._size[::-1]:
            return out
        return np.asarray(cv2.resize(out, self._size), dtype=np.float32)


class Raft(FlowEstimator):
    name = "raft"
    pix_fmt = "rgb24"

    def __init__(self, allow_download: bool) -> None:
        try:
            import torch
            from torchvision.models.optical_flow import Raft_Small_Weights, raft_small
        except ImportError as exc:
            raise FlowUnavailable(f"torch/torchvision missing ({exc})") from exc
        if not torch.cuda.is_available():
            raise FlowUnavailable("torch has no CUDA device")
        weights = Raft_Small_Weights.DEFAULT
        if not allow_download and not _cached(torch, weights.url):
            raise FlowUnavailable(
                "RAFT weights are not downloaded. Pass allow_download=true (CLI: -p "
                "allow_download=true) to fetch them once (~4 MB from download.pytorch.org)"
            )
        if allow_download and not _cached(torch, weights.url):
            log.warning("Downloading RAFT weights from %s (one time).", weights.url)
        self._torch = torch
        self._model = raft_small(weights=weights).eval().to("cuda")

    def estimate(self, prev: Image, cur: Image) -> Flow:
        torch = self._torch

        def tensor(image: Image) -> Any:
            t = torch.from_numpy(image).permute(2, 0, 1)[None].to("cuda", torch.float32)
            return t / 127.5 - 1.0

        with torch.no_grad():
            flows = self._model(tensor(cur), tensor(prev), num_flow_updates=8)
        return np.asarray(flows[-1][0].permute(1, 2, 0).cpu().numpy(), dtype=np.float32)


def _cached(torch: object, url: str) -> bool:
    import os
    from urllib.parse import urlparse

    hub: str = torch.hub.get_dir()  # type: ignore[attr-defined]
    return (Path(hub) / "checkpoints" / os.path.basename(urlparse(url).path)).is_file()


# ---------------------------------------------------------------------- selection


class FallbackEstimator(FlowEstimator):
    """Runs the first estimator; if it raises, switches to the next with one warning."""

    def __init__(self, chain: list[FlowEstimator]) -> None:
        self._chain = chain
        self.name = chain[0].name
        self.pix_fmt = chain[0].pix_fmt

    def estimate(self, prev: Image, cur: Image) -> Flow:
        while True:
            current = self._chain[0]
            try:
                return current.estimate(_as(prev, current), _as(cur, current))
            except Exception as exc:  # noqa: BLE001 - any GPU/library failure means "try the next"
                if len(self._chain) == 1:
                    raise
                self._chain.pop(0)
                log.warning(
                    "Optical flow backend %s failed (%s). Falling back to %s.",
                    current.name,
                    str(exc).splitlines()[0] if str(exc) else type(exc).__name__,
                    self._chain[0].name,
                )
                self.name = self._chain[0].name


def _as(image: Image, estimator: FlowEstimator) -> Image:
    """Convert an RGB frame to what ``estimator`` wants (gray or RGB)."""
    if estimator.pix_fmt == "gray" and image.ndim == 3:
        return np.asarray(cv2.cvtColor(image, cv2.COLOR_RGB2GRAY), dtype=np.uint8)
    return image


def make_estimator(
    backend: str, size: tuple[int, int], allow_download: bool = False
) -> FlowEstimator:
    """Build the estimator for ``backend`` (``auto`` walks :data:`AUTO_ORDER`).

    Never raises for an unavailable backend: it logs one warning (explicit request) or one
    info line (auto) and uses the next one; CPU Farneback always works.  The returned object
    accepts RGB frames and also falls back at run time if a GPU backend fails mid-clip.
    """
    if backend not in BACKENDS:
        raise ValueError(f"Unknown flow backend {backend!r}; choose from: {', '.join(BACKENDS)}.")
    builders: dict[str, Callable[[], FlowEstimator]] = {
        "nvof": lambda: Nvof(size),
        "cuda_farneback": FarnebackCuda,
        "raft": lambda: Raft(allow_download),
        "farneback": FarnebackCpu,
    }
    order = AUTO_ORDER if backend == "auto" else (backend, "farneback")
    chain: list[FlowEstimator] = []
    reasons: list[str] = []
    for name in order:
        try:
            chain.append(builders[name]())
        except FlowUnavailable as exc:
            reasons.append(f"{name}: {exc}")
    if reasons and chain and chain[0].name != (order[0] if backend != "auto" else AUTO_ORDER[0]):
        level = logging.INFO if backend == "auto" else logging.WARNING
        log.log(level, "Optical flow: using %s. Skipped: %s", chain[0].name, "; ".join(reasons))
    # keep every working backend as a runtime fallback, ending with CPU Farneback
    return FallbackEstimator(chain)


# ------------------------------------------------------------------- flow -> field


def work_size(width: int, height: int) -> tuple[int, int]:
    """Working resolution for flow: about :data:`WORK_HEIGHT` high, multiples of 8."""
    h = min(height, WORK_HEIGHT)
    w = max(8, round(width * h / height / 8) * 8)
    return w, max(8, round(h / 8) * 8)


def flow_to_vectors(
    flow: Flow, grid: tuple[int, int], target_size: tuple[int, int], fcode: int = DEFAULT_FCODE
) -> NDArray[np.int16]:
    """Pool ``flow`` (pixels at its own resolution) to ``grid`` macroblocks of half-pel vectors."""
    rows, cols = grid
    h, w = flow.shape[:2]
    pooled = cv2.resize(flow, (cols, rows), interpolation=cv2.INTER_AREA)
    pooled[..., 0] *= target_size[0] / w  # flow pixels -> target pixels
    pooled[..., 1] *= target_size[1] / h
    lo, hi = fcode_range(fcode)
    scaled = np.asarray(pooled * HALF_PEL, dtype=np.float32)
    return np.clip(to_int16(scaled), lo, hi).astype(np.int16)


def flow_field(
    source: Path,
    *,
    target_size: tuple[int, int] | None = None,
    backend: str = "auto",
    allow_download: bool = False,
    profile: HwProfile | None = None,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
) -> MotionField:
    """Compute a motion field for every frame of ``source`` with optical flow.

    Parameters
    ----------
    target_size
        ``(width, height)`` whose 16x16 macroblock grid the field should have; default is
        the source's own size.  Frame 0 has no previous frame, so it is zeros and invalid.
    """
    info = probe(source)
    width, height = target_size or (info.width, info.height)
    grid = (max(1, round(height / 16)), max(1, round(width / 16)))
    ww, wh = work_size(info.width, info.height)
    estimator = make_estimator(backend, (ww, wh), allow_download)
    profile = profile or hwmod.detect()
    vectors = [np.zeros((*grid, 2), dtype=np.int16)]
    prev: Image | None = None
    for n, frame in enumerate(iter_frames(source, ww, wh, "rgb24", profile=profile, cancel=cancel)):
        if cancel is not None and cancel.is_set():
            raise Cancelled("Cancelled by user.", ["flow"])
        if prev is not None:
            flow = estimator.estimate(prev, frame)
            vectors.append(flow_to_vectors(flow, grid, (width, height)))
        prev = frame
        if on_progress is not None:
            on_progress({"frame": str(n + 1), "speed": estimator.name, "progress": "continue"})
    if prev is None:
        raise ValueError(f"{source} produced no frames; is it a valid video?")
    valid = np.ones((len(vectors), *grid), dtype=bool)
    valid[0] = False
    return MotionField(np.stack(vectors), valid, float(info.fps))
