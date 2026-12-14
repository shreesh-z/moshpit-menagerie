"""``MotionField``: the motion vectors of a whole clip as one numpy array.

Layout
------
``vectors`` is ``int16[frames, rows, cols, 2]`` with the last axis ``(dx, dy)`` in
**half-pel units** (what MPEG-4 stores: 2 units = 1 pixel).  ``valid`` is
``bool[frames, rows, cols]``: False where a macroblock has no vector (I-frames, intra
macroblocks).  ``rows`` / ``cols`` is the macroblock grid (16x16 pixels each).

All methods return a new field; nothing is modified in place.  Maths is done in
float32 and rounded back to int16 (clipped, so it can never wrap).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
from numpy.typing import NDArray

HALF_PEL = 2  # vector units per pixel
TimeMode = Literal["stretch", "loop", "pingpong"]


class FieldError(ValueError):
    """Shapes or arguments do not make sense together."""


def to_int16(values: NDArray[np.floating], limit: int = 32767) -> NDArray[np.int16]:
    """Round and clip to int16 (and to ``+-limit``)."""
    return np.clip(np.rint(values), -limit, limit).astype(np.int16)


def fcode_range(fcode: int) -> tuple[int, int]:
    """Legal MPEG-4 vector range ``(min, max)`` in half-pel units for an f_code."""
    return -(1 << (4 + fcode)), (1 << (4 + fcode)) - 1


@dataclass(frozen=True)
class MotionField:
    """Per-macroblock motion vectors for every frame of a clip."""

    vectors: NDArray[np.int16]
    valid: NDArray[np.bool_]
    fps: float

    def __post_init__(self) -> None:
        if self.vectors.ndim != 4 or self.vectors.shape[-1] != 2:
            raise FieldError(f"vectors must be [frames, rows, cols, 2], got {self.vectors.shape}.")
        if self.valid.shape != self.vectors.shape[:3]:
            raise FieldError("valid mask must match vectors' [frames, rows, cols].")

    # ------------------------------------------------------------------ geometry

    @property
    def n_frames(self) -> int:
        return int(self.vectors.shape[0])

    @property
    def grid(self) -> tuple[int, int]:
        """Macroblock grid as ``(rows, cols)``."""
        return int(self.vectors.shape[1]), int(self.vectors.shape[2])

    # ------------------------------------------------------------------- resampling

    def resample_space(self, rows: int, cols: int) -> MotionField:
        """Bilinearly resample to a ``rows x cols`` macroblock grid.

        Vector values are kept as they are (not rescaled by the size ratio); use
        :meth:`gain` for that.  Validity is resampled too and rounded to a mask.
        """
        if (rows, cols) == self.grid:
            return self
        src = self.vectors.astype(np.float32)
        out = _bilinear(src, rows, cols)
        valid = _bilinear(self.valid[..., None].astype(np.float32), rows, cols)[..., 0] >= 0.5
        return replace(self, vectors=to_int16(out), valid=valid)

    def resample_time(self, n_frames: int, mode: TimeMode = "stretch") -> MotionField:
        """Fit the field to ``n_frames`` frames.

        ``stretch`` interpolates linearly over the whole clip, ``loop`` repeats it,
        ``pingpong`` plays forwards then backwards.
        """
        if n_frames < 1:
            raise FieldError("n_frames must be at least 1.")
        if mode == "stretch":
            return self._stretch(n_frames)
        n = self.n_frames
        t = np.arange(n_frames)
        if mode == "loop":
            idx = t % n
        elif mode == "pingpong":
            period = max(1, 2 * (n - 1))
            phase = t % period
            idx = np.where(phase < n, phase, period - phase)
        else:
            raise FieldError(f"Unknown time mode {mode!r}: use stretch, loop or pingpong.")
        return replace(self, vectors=self.vectors[idx], valid=self.valid[idx])

    def _stretch(self, n_frames: int) -> MotionField:
        """Linear interpolation over the clip; invalid frames never dilute valid ones."""
        n = self.n_frames
        pos = np.linspace(0, n - 1, n_frames)
        lo = np.floor(pos).astype(int)
        hi = np.minimum(lo + 1, n - 1)
        frac = (pos - lo).astype(np.float32)[:, None, None]
        w_lo = (1 - frac) * self.valid[lo]
        w_hi = frac * self.valid[hi]
        total = w_lo + w_hi
        mixed = self.vectors[lo] * w_lo[..., None] + self.vectors[hi] * w_hi[..., None]
        mixed = mixed / np.where(total > 0, total, 1.0)[..., None]
        return replace(self, vectors=to_int16(mixed), valid=total > 0)

    # ----------------------------------------------------------------- arithmetic

    def blend(self, other: MotionField, weight: float | NDArray[np.floating] = 0.5) -> MotionField:
        """``(1 - w) * self + w * other``; ``other`` must have the same shape.

        ``weight`` may be a scalar or an array broadcastable to ``[frames, rows, cols]``
        (a per-macroblock map).  Where ``other`` has no vector the result keeps ``self``.
        """
        if other.vectors.shape != self.vectors.shape:
            raise FieldError(
                f"Cannot blend fields of shape {self.vectors.shape} and {other.vectors.shape}; "
                "resample_space / resample_time one of them first."
            )
        w = np.asarray(weight, dtype=np.float32)
        if w.ndim == 2:
            w = w[None]  # one map for every frame
        w = np.where(other.valid, w, 0.0)[..., None]
        mixed = self.vectors * (1 - w) + other.vectors * w
        return replace(self, vectors=to_int16(mixed))

    def gain(self, factor: float) -> MotionField:
        """Multiply every vector by ``factor``."""
        return replace(self, vectors=to_int16(self.vectors.astype(np.float32) * factor))

    def mask(self, keep: NDArray[np.bool_]) -> MotionField:
        """Zero the vectors outside ``keep`` (``[rows, cols]`` or ``[frames, rows, cols]``)."""
        keep = np.asarray(keep, dtype=bool)
        if keep.ndim == 2:
            keep = keep[None]
        return replace(self, vectors=np.where(keep[..., None], self.vectors, 0).astype(np.int16))

    def clip_fcode(self, fcode: int) -> MotionField:
        """Clamp every vector to the legal range of ``fcode``."""
        lo, hi = fcode_range(fcode)
        return replace(self, vectors=np.clip(self.vectors, lo, hi).astype(np.int16))


def _bilinear(src: NDArray[np.float32], rows: int, cols: int) -> NDArray[np.float32]:
    """Bilinear resize of the last-but-one two spatial axes of ``[T, R, C, K]``."""
    _, r0, c0, _ = src.shape
    ys = _sample_positions(r0, rows)
    xs = _sample_positions(c0, cols)
    y0, x0 = np.floor(ys).astype(int), np.floor(xs).astype(int)
    y1, x1 = np.minimum(y0 + 1, r0 - 1), np.minimum(x0 + 1, c0 - 1)
    fy = (ys - y0).astype(np.float32)[None, :, None, None]
    fx = (xs - x0).astype(np.float32)[None, None, :, None]
    top = src[:, y0][:, :, x0] * (1 - fx) + src[:, y0][:, :, x1] * fx
    bottom = src[:, y1][:, :, x0] * (1 - fx) + src[:, y1][:, :, x1] * fx
    return np.asarray(top * (1 - fy) + bottom * fy, dtype=np.float32)


def _sample_positions(src_n: int, dst_n: int) -> NDArray[np.float64]:
    """Source coordinates of each destination cell centre (cell-centred mapping)."""
    centres = (np.arange(dst_n) + 0.5) * src_n / dst_n - 0.5
    return np.clip(centres, 0, src_n - 1)
