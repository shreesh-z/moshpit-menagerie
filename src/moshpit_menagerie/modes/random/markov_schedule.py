"""markov_schedule: a timeline of modes chosen by a Markov chain.

What you get
    The clip is cut into segments of random length; each segment gets one mode (with sampled
    parameters, limited to that segment's time range).  Which mode follows which is decided by
    a transition matrix, so you can make "melt usually leads to bloom" or "go clean after a
    stutter".  An optional ``clean`` state leaves a segment untouched.

How it works
    Segment boundaries come from a Dirichlet draw over ``duration``.  The chain starts in
    ``start`` (or a random state) and moves with ``matrix[state] -> next``.  The default matrix
    keeps a state with probability ``stickiness`` and spreads the rest evenly.  The matrix used
    is stored in the recipe's ``[meta]`` table so you can edit it and generate again.

Parameters
    modes        States of the chain (mode names).
    matrix       Row-stochastic transition weights, ``{from: {to: weight}}`` or a nested list.
    n_segments   Number of segments.
    include_clean  Add a ``clean`` state (segment with no effect).
    stickiness   Default probability of staying in the same state.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.core import pipeline
from moshpit_menagerie.core.recipe import Recipe, Step
from moshpit_menagerie.modes.base import ParamError
from moshpit_menagerie.modes.random.sampling import (
    DEFAULT_CATEGORIES,
    candidate_modes,
    get_modes,
    make_step,
)

CLEAN = "clean"


def build_matrix(
    states: Sequence[str],
    matrix: Mapping[str, Mapping[str, float]] | Sequence[Sequence[float]] | None,
    stickiness: float = 0.3,
) -> NDArray[np.float64]:
    """A row-normalised transition matrix for ``states`` (default: sticky, otherwise uniform)."""
    n = len(states)
    if matrix is None:
        weights = np.full((n, n), (1.0 - stickiness) / max(n - 1, 1))
        np.fill_diagonal(weights, stickiness if n > 1 else 1.0)
    elif isinstance(matrix, Mapping):
        unknown = (set(matrix) | {k for row in matrix.values() for k in row}) - set(states)
        if unknown:
            raise ParamError(
                f"Matrix mentions unknown states {sorted(unknown)}; states: {list(states)}."
            )
        weights = np.array([[float(matrix.get(a, {}).get(b, 0.0)) for b in states] for a in states])
    else:
        weights = np.array(matrix, dtype=float)
        if weights.shape != (n, n):
            raise ParamError(
                f"Matrix must be {n}x{n} for states {list(states)}, got {weights.shape}."
            )
    if (weights < 0).any():
        raise ParamError("Transition weights must not be negative.")
    sums = weights.sum(axis=1)
    if (sums == 0).any():
        bad = states[int(np.argmin(sums))]
        raise ParamError(f"Row {bad!r} of the transition matrix sums to zero; give it a way out.")
    result: NDArray[np.float64] = weights / sums[:, None]
    return result


def markov_schedule(
    input_path: Path,
    seed: int,
    *,
    duration: float,
    modes: Sequence[str] | None = None,
    matrix: Mapping[str, Mapping[str, float]] | Sequence[Sequence[float]] | None = None,
    n_segments: int = 8,
    include_clean: bool = True,
    stickiness: float = 0.3,
    start: str | None = None,
    partner: str | None = None,
    wildness: float = 0.5,
    codec: str = "h264",
    quality: int = 20,
    ffglitch_dir: str | None = None,
) -> Recipe:
    """Return a recipe whose segments follow a Markov chain over modes (never renders)."""
    rng = np.random.default_rng(seed)
    if modes is None:
        pool = candidate_modes(DEFAULT_CATEGORIES, partner)
        names = [m.name for m in pool]
    else:
        names = list(modes)
        get_modes(names)  # validates the names
    states = [*names, CLEAN] if include_clean and CLEAN not in names else names
    weights = build_matrix(states, matrix, stickiness)
    if start is not None and start not in states:
        raise ParamError(f"start={start!r} is not one of the states {states}.")
    length = rng.dirichlet(np.ones(n_segments)) * duration
    bounds = np.concatenate([[0.0], np.cumsum(length)])
    state = states.index(start) if start else int(rng.integers(len(states)))
    steps: list[Step] = []
    path: list[str] = []
    for k in range(n_segments):
        name = states[state]
        path.append(name)
        if name != CLEAN:
            region = (round(float(bounds[k]), 2), round(float(bounds[k + 1]), 2))
            if region[1] > region[0]:
                steps.append(make_step(get_modes([name])[0], rng, wildness, partner, region))
        state = int(rng.choice(len(states), p=weights[state]))
    meta: dict[str, Any] = {
        "generator": "markov_schedule", "states": states, "matrix": weights.round(4).tolist(),
        "path": path, "wildness": wildness,
    }  # fmt: skip
    return pipeline.make_recipe(input_path, steps, seed, codec=codec, quality=quality,
                                ffglitch_dir=ffglitch_dir, meta=meta)  # fmt: skip
