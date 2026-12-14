"""mutate: evolve a recipe by small random changes (interactive evolution).

What you get
    A recipe that is *like* its parent but different: parameters nudged, now and then a mode
    swapped for another.  Ask for four mutants, preview them, keep the one you like, mutate
    that, and so on.

How it works
    Numeric parameters get Gaussian jitter with a standard deviation of ``sigma`` times the
    parameter's declared range (clipped back into it; integers are rounded).  Booleans flip and
    choices are re-picked with a probability that grows with ``sigma``.  Each step swaps to a
    different compatible mode with probability ``p_swap``, keeping its regions.  The render seed
    is redrawn so stochastic modes (stutter, splice_swap, noise_flow) vary too.  A recipe with a
    ``flow_warp`` step has no other modes to swap to, so only its parameters change.

Parameters
    sigma   Jitter size as a fraction of each range (0.1-0.2 is gentle, 0.5 is a big leap).
    p_swap  Chance per step of replacing the mode.
    wildness  How far a *swapped-in* mode's parameters stray from their defaults.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from moshpit_menagerie.core import pipeline
from moshpit_menagerie.core.recipe import Recipe, Step
from moshpit_menagerie.modes.base import get_mode, param_specs
from moshpit_menagerie.modes.random.sampling import (
    DEFAULT_CATEGORIES,
    candidate_modes,
    round_value,
    sample_params,
)
from moshpit_menagerie.modes.transfer.base import WarpMode


def mutate(
    recipe: Recipe,
    seed: int,
    *,
    sigma: float = 0.15,
    p_swap: float = 0.1,
    wildness: float = 0.3,
    categories: tuple[str, ...] = DEFAULT_CATEGORIES + ("transfer",),
    ffglitch_dir: str | None = None,
) -> Recipe:
    """Return a mutated copy of ``recipe`` (never renders)."""
    rng = np.random.default_rng(seed)
    partner = _partner(recipe)
    steps = [
        _mutate_step(s, rng, sigma, p_swap, wildness, categories, partner) for s in recipe.steps
    ]
    meta = {**recipe.meta, "generator": "mutate", "sigma": sigma, "p_swap": p_swap,
            "parent_seed": recipe.seed}  # fmt: skip
    return pipeline.make_recipe(
        Path(recipe.main_input().path), steps, int(rng.integers(0, 2**31 - 1)),
        codec=recipe.codec, quality=recipe.quality, ffglitch_dir=ffglitch_dir,
        known_hashes={i.path: i.sha256 for i in recipe.inputs if i.sha256}, meta=meta,
    )  # fmt: skip


def mutants(recipe: Recipe, n: int, seed: int, **kwargs: Any) -> list[Recipe]:
    """``n`` independent mutants of ``recipe`` (e.g. 4 for the GUI's side-by-side view)."""
    return [mutate(recipe, int(np.random.SeedSequence([seed, i]).generate_state(1)[0]), **kwargs)
            for i in range(n)]  # fmt: skip


def _partner(recipe: Recipe) -> str | None:
    """The second clip of the recipe, if it has one (used when swapping in modes that need it)."""
    return next((i.path for i in recipe.inputs if i.role != "input"), None)


def _mutate_step(
    step: Step, rng: np.random.Generator, sigma: float, p_swap: float, wildness: float,
    categories: tuple[str, ...], partner: str | None,
) -> Step:  # fmt: skip
    mode = get_mode(step.mode)
    swap_draw = float(rng.random())
    pool_draw = float(rng.random())
    if swap_draw < p_swap and not isinstance(mode, WarpMode):
        others = [m for m in candidate_modes(categories, partner) if m.name != mode.name]
        if others:
            new = others[int(pool_draw * len(others)) % len(others)]
            params = sample_params(new, rng, wildness, partner)
            if step.params.get("regions"):
                params["regions"] = step.params["regions"]
            return Step(new.name, params)
    params = dict(step.params)
    for spec in param_specs(mode.Params):
        if spec.name == "regions" or spec.is_file:
            continue
        noise, flip = float(rng.normal()), float(rng.random())  # stable: two draws per parameter
        current = params.get(spec.name, spec.default)
        if spec.choices:
            if flip < sigma:
                params[spec.name] = spec.choices[int(rng.integers(len(spec.choices)))]
        elif spec.type is bool:
            if flip < sigma * 0.5:
                params[spec.name] = not current
        elif spec.range is not None and spec.type in (int, float):
            span = spec.range.hi - spec.range.lo
            value = min(max(float(current) + noise * sigma * span, spec.range.lo), spec.range.hi)
            params[spec.name] = round_value(value, spec.type)
    return Step(step.mode, params)
