"""predator_prey: organic boom-and-bust glitch cycles from Lotka-Volterra dynamics.

What you get
    Glitching that swells, peaks, collapses into clean footage and swells again, with the
    rhythm of a predator-prey cycle: slow, slightly lopsided waves instead of a metronome.

How it works
    The Lotka-Volterra equations ``dx/dt = a*x - b*x*y`` (prey) and ``dy/dt = d*x*y - g*y``
    (predators) are integrated with RK4, one step of length ``dt`` per time slice.  The chosen
    population (``which``) is rescaled to 0..1 over the run and becomes the intensity of one
    mode parameter (see ``envelope.py``); slices below ``threshold`` stay clean (the "bust").

Parameters
    which                  ``prey``, ``predator`` or ``ratio`` (prey share of the total).
    alpha, beta, gamma, delta  The usual coefficients.
    prey0, pred0           Starting populations relative to equilibrium (1.0 = in balance).
    dt                     Simulated time per slice: bigger = faster cycles.
    mode, param, n_slices, depth, threshold, max_growth   As in ``logistic_chaos``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.core.recipe import Recipe
from moshpit_menagerie.modes.base import ParamError
from moshpit_menagerie.modes.random.envelope import envelope_recipe

WHICH = ("prey", "predator", "ratio")


def lotka_volterra(
    n: int, alpha: float, beta: float, gamma: float, delta: float,
    prey0: float, pred0: float, dt: float,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:  # fmt: skip
    """``n`` samples of ``(prey, predator)`` with RK4 steps of ``dt`` (absolute populations)."""

    def deriv(x: float, y: float) -> tuple[float, float]:
        return alpha * x - beta * x * y, delta * x * y - gamma * y

    x, y = prey0 * gamma / delta, pred0 * alpha / beta
    prey, pred = np.empty(n), np.empty(n)
    for k in range(n):
        k1 = deriv(x, y)
        k2 = deriv(x + dt / 2 * k1[0], y + dt / 2 * k1[1])
        k3 = deriv(x + dt / 2 * k2[0], y + dt / 2 * k2[1])
        k4 = deriv(x + dt * k3[0], y + dt * k3[1])
        x += dt / 6 * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0])
        y += dt / 6 * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1])
        prey[k], pred[k] = x, y
    return prey, pred


def normalise(series: NDArray[np.float64]) -> NDArray[np.float64]:
    """Rescale to 0..1 (a flat series becomes 0.5)."""
    lo, hi = float(series.min()), float(series.max())
    if hi - lo < 1e-12:
        return np.full_like(series, 0.5)
    result: NDArray[np.float64] = (series - lo) / (hi - lo)
    return result


def predator_prey(
    input_path: Path,
    seed: int,
    *,
    duration: float,
    which: str = "prey",
    mode: str = "bloom",
    param: str | None = None,
    alpha: float = 1.0,
    beta: float = 1.0,
    gamma: float = 1.0,
    delta: float = 1.0,
    prey0: float = 1.6,
    pred0: float = 0.7,
    dt: float = 0.35,
    n_slices: int = 24,
    depth: float = 0.3,
    threshold: float = 0.3,
    max_growth: float = 1.0,
    base_params: dict[str, Any] | None = None,
    partner: str | None = None,
    codec: str = "h264",
    quality: int = 20,
    ffglitch_dir: str | None = None,
) -> Recipe:
    """Return a recipe whose intensity follows a predator-prey cycle (never renders)."""
    if which not in WHICH:
        raise ParamError(f"which must be one of: {', '.join(WHICH)}.")
    if min(alpha, beta, gamma, delta, dt, prey0, pred0) <= 0:
        raise ParamError(
            "Lotka-Volterra coefficients, dt and starting populations must be positive."
        )
    prey, pred = lotka_volterra(n_slices, alpha, beta, gamma, delta, prey0, pred0, dt)
    chosen = {"prey": prey, "predator": pred, "ratio": prey / (prey + pred)}[which]
    meta = {
        "generator": "predator_prey", "which": which, "alpha": alpha, "beta": beta,
        "gamma": gamma, "delta": delta, "prey0": prey0, "pred0": pred0, "dt": dt,
    }  # fmt: skip
    return envelope_recipe(
        input_path, seed, normalise(chosen), mode=mode, param=param, duration=duration,
        depth=depth, threshold=threshold, base_params=base_params, partner=partner, meta=meta,
        codec=codec, quality=quality, ffglitch_dir=ffglitch_dir, max_growth=max_growth,
    )  # fmt: skip
