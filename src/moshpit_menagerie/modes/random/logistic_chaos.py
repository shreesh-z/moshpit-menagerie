"""logistic_chaos: glitch intensity driven by the logistic map.

What you get
    Bursts of glitching whose pattern depends on ``r``: a steady pulse (order), then a pulse
    that alternates between two levels, four, eight... (period doubling), then irregular,
    unpredictable bursts (chaos).  Sweep ``r`` over the clip (``r_end``) to hear/see the road
    from order to chaos in one video.

How it works
    ``x <- r * x * (1 - x)`` is iterated once per time slice.  The value of ``x`` (0..1) is the
    intensity of one parameter of one mode for that slice; slices under ``threshold`` stay clean.
    Landmarks for ``r``: below 3 a fixed point, 3 to ~3.449 period 2, ~3.449 to ~3.544 period 4,
    ~3.57 onwards chaos (with windows of order).

Parameters
    mode, param  What gets driven (see ``envelope.py`` for the default parameter per mode).
    r, r_end     Growth rate (2.5..4.0); with ``r_end`` it is swept linearly over the slices.
    x0           Starting value (not 0, 0.5 or 1, which are special points).
    burn_in      Iterations discarded first so the start-up transient is gone.
    n_slices     Number of time slices.
    depth        Fraction of the parameter's range the intensity can reach.
    threshold    Intensity below this leaves the slice clean.
    max_growth   Cap for parameters that add frames (bloom ``repeats``, ...): at most this many
                 slices' worth of frames per slice, so the clip stays under 1 + max_growth times
                 as long.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.core.recipe import Recipe
from moshpit_menagerie.modes.base import ParamError
from moshpit_menagerie.modes.random.envelope import envelope_recipe


def logistic_series(
    n: int, r: float, r_end: float | None = None, x0: float = 0.4, burn_in: int = 0
) -> NDArray[np.float64]:
    """``n`` values of the logistic map, with ``r`` swept to ``r_end`` if given."""
    if not 0.0 < x0 < 1.0:
        raise ParamError("x0 must be strictly between 0 and 1.")
    x = x0
    for _ in range(burn_in):
        x = r * x * (1.0 - x)
    rs = np.full(n, r) if r_end is None else np.linspace(r, r_end, n)
    out = np.empty(n)
    for k in range(n):
        x = float(rs[k]) * x * (1.0 - x)
        out[k] = x
    return out


def logistic_chaos(
    input_path: Path,
    seed: int,
    *,
    duration: float,
    mode: str = "bloom",
    param: str | None = None,
    r: float = 3.7,
    r_end: float | None = None,
    x0: float = 0.4,
    burn_in: int = 50,
    n_slices: int = 24,
    depth: float = 0.3,
    threshold: float = 0.25,
    max_growth: float = 1.0,
    base_params: dict[str, Any] | None = None,
    partner: str | None = None,
    codec: str = "h264",
    quality: int = 20,
    ffglitch_dir: str | None = None,
) -> Recipe:
    """Return a recipe whose intensity follows the logistic map (never renders)."""
    if not 2.5 <= r <= 4.0 or (r_end is not None and not 2.5 <= r_end <= 4.0):
        raise ParamError("r must be between 2.5 and 4.0 (the map is bounded only up to 4).")
    series = logistic_series(n_slices, r, r_end, x0, burn_in if r_end is None else 0)
    meta = {"generator": "logistic_chaos", "r": r, "r_end": r_end, "x0": x0, "burn_in": burn_in}
    return envelope_recipe(
        input_path, seed, series, mode=mode, param=param, duration=duration, depth=depth,
        threshold=threshold, base_params=base_params, partner=partner, meta=meta, codec=codec,
        quality=quality, ffglitch_dir=ffglitch_dir, max_growth=max_growth,
    )  # fmt: skip
