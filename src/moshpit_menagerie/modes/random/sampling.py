"""Shared helpers for the randomizers.

Every randomizer takes a ``numpy.random.Generator`` built from its seed and returns a
:class:`~moshpit_menagerie.core.recipe.Recipe`.  To keep results stable, helpers always draw
the *same number* of random values per parameter, whatever branch they take: adding a mode or
changing a default never shifts the random stream of the parameters after it.

``wildness`` blends between a parameter's default (0) and a uniform draw over its declared
``Range`` (1), so ``0.5`` gives lively but usually still watchable results.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

from moshpit_menagerie.core.recipe import Step
from moshpit_menagerie.modes.base import (
    Mode,
    ParamError,
    ParamSpec,
    all_modes,
    get_mode,
    param_specs,
)
from moshpit_menagerie.modes.transfer.base import WarpMode

DEFAULT_CATEGORIES = ("classic", "vector")


def round_value(value: float, kind: type) -> Any:
    """Round to a TOML-friendly number of the parameter's own type."""
    return int(round(value)) if kind is int else round(float(value), 3)


def numeric_specs(mode: Mode) -> list[ParamSpec]:
    """The mode's range-annotated numeric parameters (``regions`` and files excluded)."""
    return [
        s for s in param_specs(mode.Params)
        if s.range is not None and s.type in (int, float) and not s.is_file
    ]  # fmt: skip


def sample_value(spec: ParamSpec, rng: np.random.Generator, wildness: float) -> Any:
    """Draw one parameter value (always consumes exactly two random numbers)."""
    u, v = float(rng.random()), float(rng.random())
    default = spec.default
    if spec.choices:
        return (
            spec.choices[int(u * len(spec.choices)) % len(spec.choices)]
            if v < wildness
            else default
        )
    if spec.type is bool:
        return bool(u < 0.5) if v < wildness else default
    if spec.range is not None and spec.type in (int, float):
        lo, hi = spec.range.lo, spec.range.hi
        value = default + wildness * ((lo + u * (hi - lo)) - default)
        return round_value(min(max(value, lo), hi), spec.type)
    return default


def sample_params(
    mode: Mode, rng: np.random.Generator, wildness: float, files: str | None = None
) -> dict[str, Any]:
    """Sample every parameter of ``mode``; file parameters are set to ``files``."""
    params: dict[str, Any] = {}
    for spec in param_specs(mode.Params):
        if spec.name == "regions":
            continue
        if spec.is_file:
            params[spec.name] = files or ""
        else:
            params[spec.name] = sample_value(spec, rng, wildness)
    return params


def needs_partner(mode: Mode) -> bool:
    """Does the mode need a second clip (a file parameter)?"""
    return any(s.is_file for s in param_specs(mode.Params))


def candidate_modes(
    categories: Sequence[str], partner: str | None, *, allow_warp: bool = False
) -> list[Mode]:
    """Modes a randomizer may pick, sorted for a stable order."""
    chosen = [
        m for m in all_modes()
        if m.category in categories
        and (partner or not needs_partner(m))
        and (allow_warp or not isinstance(m, WarpMode))
    ]  # fmt: skip
    if not chosen:
        raise ParamError(
            f"No modes available for categories {list(categories)}"
            + ("" if partner else " (transfer modes and cross_mosh need a partner clip)")
            + "."
        )
    return chosen


def random_region(rng: np.random.Generator, duration: float) -> tuple[float, float]:
    """A random time range covering 10-60 % of ``duration`` (always draws two numbers)."""
    length = float(rng.uniform(0.1, 0.6)) * duration
    start = float(rng.uniform(0.0, 1.0)) * (duration - length)
    return round(start, 2), round(start + length, 2)


def make_step(
    mode: Mode, rng: np.random.Generator, wildness: float, partner: str | None,
    region: tuple[float, float] | None = None,
) -> Step:  # fmt: skip
    """A step for ``mode`` with sampled params, optionally limited to ``region``."""
    params = sample_params(mode, rng, wildness, partner)
    if region is not None:
        params["regions"] = [list(region)]
    return Step(mode.name, params)


def get_modes(names: Sequence[str]) -> list[Mode]:
    """Look modes up by name (clear error for typos)."""
    return [get_mode(n) for n in names]
