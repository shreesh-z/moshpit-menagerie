"""Turn an intensity series (0..1 per time slice) into a recipe.

Used by ``logistic_chaos`` and ``predator_prey``: one mode, one parameter, many time slices.
Slices below ``threshold`` are *clean* (no step); the others get the parameter set to
``lo + v * depth * (hi - lo)`` of its declared range, limited to that slice's time range.
The steps are listed latest slice first (see :func:`envelope_recipe`).

Parameters that lengthen the clip (:data:`GROWTH_PARAM`) are capped: a slice adds at most
``max_growth`` slices' worth of frames, and the intensity spans ``lo`` to that cap (``depth``
is not used for them), so the output stays under ``1 + max_growth`` times the input length.

"More intensity" has to mean "bigger number", so each mode has a default intensity parameter
(:data:`INTENSITY_PARAM`); pass ``param`` to use another.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.core import pipeline
from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.core.recipe import Recipe, Step
from moshpit_menagerie.modes.base import ParamError, get_mode, param_specs
from moshpit_menagerie.modes.random.sampling import numeric_specs, round_value
from moshpit_menagerie.modes.transfer.base import WarpMode

INTENSITY_PARAM = {
    "bloom": "repeats", "hold_and_bleed": "burst_len", "stutter": "swap_prob",
    "rewind_smear": "chunk", "pulse": "depth", "splice_swap": "p_mix", "cross_mosh": "length",
    "melt": "gop", "drift": "dx", "sink_rise": "scale", "viscous": "window", "inertia": "beta",
    "vortex": "strength", "noise_flow": "amplitude", "quantize": "mag_step",
    "ecology_field": "max_gain", "transfer": "weight", "flow_transfer": "weight",
}  # fmt: skip

# Intensity parameters that lengthen the clip: each extra frame is one more frame of output.
# Their top is capped so a slice adds at most ``max_growth`` slices' worth of frames.
GROWTH_PARAM = {"bloom": "repeats", "hold_and_bleed": "burst_len", "pulse": "depth"}

# Defaults that make a mode do nothing inside a short slice (bloom's frame_index=10 is past
# the end of a 6-frame slice), replaced by values that always fit.
SLICE_DEFAULTS: dict[str, dict[str, Any]] = {"bloom": {"frame_index": 0}}


def growth_cap(
    mode: str, name: str, lo: float, slice_frames: float, max_growth: float
) -> float | None:
    """Largest value of a length-adding parameter for one slice (``None`` = not capped)."""
    if GROWTH_PARAM.get(mode) != name:
        return None
    return max(lo, round(slice_frames * max_growth))


def envelope_recipe(
    input_path: Path,
    seed: int,
    series: Sequence[float] | NDArray[np.floating[Any]],
    *,
    mode: str,
    param: str | None,
    duration: float,
    depth: float,
    threshold: float,
    base_params: dict[str, Any] | None,
    partner: str | None,
    meta: dict[str, Any],
    codec: str,
    quality: int,
    ffglitch_dir: str | None,
    max_growth: float = 1.0,
) -> Recipe:
    """Build the recipe for an intensity ``series`` (see the module docstring)."""
    chosen = get_mode(mode)
    if isinstance(chosen, WarpMode):
        raise ParamError("flow_warp renders the whole video itself and cannot be time-sliced.")
    name = param or INTENSITY_PARAM.get(mode)
    specs = {s.name: s for s in numeric_specs(chosen)}
    if name is None or name not in specs:
        raise ParamError(
            f"Mode {mode!r} has no default intensity parameter; pass param=NAME, one of: "
            f"{', '.join(specs) or '(none numeric)'}."
        )
    spec = specs[name]
    assert spec.range is not None
    files = {s.name: partner or "" for s in param_specs(chosen.Params) if s.is_file}
    edges = np.linspace(0.0, duration, len(series) + 1)
    slice_frames = duration / len(series) * float(probe(input_path).fps)
    cap = growth_cap(mode, name, spec.range.lo, slice_frames, max_growth)
    top = spec.range.hi if cap is None else min(cap, spec.range.hi)
    # capped parameters use the whole capped range: ``depth`` would make them too tame
    reach = 1.0 if cap is not None else depth
    steps: list[Step] = []
    for k, v in enumerate(series):
        if v < threshold:
            continue  # a clean slice
        value = spec.range.lo + float(v) * reach * (top - spec.range.lo)
        params = {
            **SLICE_DEFAULTS.get(mode, {}), **(base_params or {}), **files,
            name: round_value(value, spec.type),
        }  # fmt: skip
        params["regions"] = [[round(float(edges[k]), 2), round(float(edges[k + 1]), 2)]]
        steps.append(Step(mode, params))
    # Steps run one after another and frame modes change the clip's length, so a step's
    # regions (in seconds) are only right if nothing earlier in the list has moved them.
    # Applying the latest slice first keeps every earlier slice where it was meant to be.
    steps.reverse()
    meta = {**meta, "mode": mode, "param": name, "depth": depth, "threshold": threshold,
            "max_growth": max_growth, "cap": cap,
            "series": [round(float(v), 4) for v in series]}  # fmt: skip
    return pipeline.make_recipe(input_path, steps, seed, codec=codec, quality=quality,
                                ffglitch_dir=ffglitch_dir, meta=meta)  # fmt: skip
