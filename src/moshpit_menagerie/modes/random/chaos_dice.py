"""chaos_dice: roll the dice for a recipe.

What you get
    One to three modes chosen at random, each with parameters sampled from its declared ranges,
    optionally each limited to a random stretch of the clip.  Roll again with another seed.

How it works
    Modes are drawn without replacement from the candidates (``categories``; modes that need a
    second clip only appear if ``partner`` is given).  ``wildness`` blends each parameter between
    its default (0) and a uniform draw over its whole range (1).  If the dice pick ``flow_warp``
    (a mode that renders the whole video itself) it becomes the only step.

Parameters
    n_modes     How many modes (1-3); ``None`` lets the dice decide.
    categories  Which families to draw from.
    wildness    0..1, how far parameters stray from their defaults.
    duration    Clip length in seconds; with it, ``regions=True`` limits steps to random ranges.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np

from moshpit_menagerie.core import pipeline
from moshpit_menagerie.core.recipe import Recipe, Step
from moshpit_menagerie.modes.random.sampling import (
    DEFAULT_CATEGORIES,
    candidate_modes,
    make_step,
    random_region,
)
from moshpit_menagerie.modes.transfer.base import WarpMode


def chaos_dice(
    input_path: Path,
    seed: int,
    *,
    partner: str | None = None,
    n_modes: int | None = None,
    categories: Sequence[str] = DEFAULT_CATEGORIES,
    wildness: float = 0.5,
    duration: float | None = None,
    regions: bool = False,
    codec: str = "h264",
    quality: int = 20,
    ffglitch_dir: str | None = None,
) -> Recipe:
    """Return a random 1-3 step recipe (never renders)."""
    rng = np.random.default_rng(seed)
    count = int(rng.integers(1, 4)) if n_modes is None else min(max(n_modes, 1), 3)
    pool = candidate_modes(categories, partner, allow_warp=True)
    picks = [pool[i] for i in rng.permutation(len(pool))[:count]]
    warp = next((m for m in picks if isinstance(m, WarpMode)), None)
    if warp is not None:
        picks = [warp]  # a warp renders the final video itself: it must be alone
    steps: list[Step] = []
    for mode in picks:
        draw = random_region(rng, duration or 1.0)  # always drawn: stable random stream
        coin = float(rng.random())
        region = draw if (regions and duration is not None and coin < 0.5) else None
        steps.append(make_step(mode, rng, wildness, partner, region))
    meta = {"generator": "chaos_dice", "wildness": wildness, "categories": list(categories)}
    return pipeline.make_recipe(input_path, steps, seed, codec=codec, quality=quality,
                                ffglitch_dir=ffglitch_dir, meta=meta)  # fmt: skip
