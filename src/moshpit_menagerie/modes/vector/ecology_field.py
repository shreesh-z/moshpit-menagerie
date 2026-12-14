"""ecology_field: two regions whose motion strength rises and falls like predator and prey.

What it looks like
    Part of the picture surges with movement while the other part calms down, then the
    roles swap, over and over: a slow, organic boom-and-bust of glitching.

Why it happens
    The frame is split into two regions.  Region A's vectors are multiplied by a "prey"
    population and region B's by a "predator" population.  The populations follow the
    Lotka-Volterra equations
    ``dx/dt = alpha*x - beta*x*y`` and ``dy/dt = delta*x*y - gamma*y``,
    which oscillate: prey booms, predators follow, prey crashes, predators starve.
    Populations are expressed relative to their equilibrium, so 1.0 means "unchanged".

Parameters
    alpha, beta, gamma, delta  The Lotka-Volterra coefficients.
    dt        Time step per frame (bigger = faster cycles).
    prey0, pred0  Starting populations relative to equilibrium.
    pattern   ``halves`` (left = prey, right = predator) or ``checker``.
    cell      Checker cell size in macroblocks.
    max_gain  Upper limit of the multiplier.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.modes.base import Choice, Doc, ModeParams, Range, register
from moshpit_menagerie.modes.vector.base import MV, State, VectorMode


@dataclass(frozen=True)
class EcologyParams(ModeParams):
    alpha: Annotated[float, Range(0.1, 3.0), Doc("Prey growth rate.")] = 1.0
    beta: Annotated[float, Range(0.1, 3.0), Doc("Predation rate.")] = 1.0
    gamma: Annotated[float, Range(0.1, 3.0), Doc("Predator death rate.")] = 1.0
    delta: Annotated[float, Range(0.1, 3.0), Doc("Predator growth per prey eaten.")] = 1.0
    dt: Annotated[float, Range(0.001, 0.5), Doc("Simulation time per frame.")] = 0.05
    prey0: Annotated[float, Range(0.1, 3.0), Doc("Starting prey relative to equilibrium.")] = 1.6
    pred0: Annotated[float, Range(0.1, 3.0), Doc("Starting predators relative to equilibrium.")] = (
        0.7
    )
    pattern: Annotated[
        str, Choice(("halves", "checker")), Doc("How the two regions are laid out.")
    ] = "halves"
    cell: Annotated[int, Range(1, 32), Doc("Checker cell size in macroblocks.")] = 4
    max_gain: Annotated[float, Range(1.0, 8.0), Doc("Upper limit of the multiplier.")] = 4.0


def step(prey: float, pred: float, p: EcologyParams) -> tuple[float, float]:
    """One RK4 step of Lotka-Volterra, in absolute populations."""

    def deriv(x: float, y: float) -> tuple[float, float]:
        return p.alpha * x - p.beta * x * y, p.delta * x * y - p.gamma * y

    k1 = deriv(prey, pred)
    k2 = deriv(prey + p.dt / 2 * k1[0], pred + p.dt / 2 * k1[1])
    k3 = deriv(prey + p.dt / 2 * k2[0], pred + p.dt / 2 * k2[1])
    k4 = deriv(prey + p.dt * k3[0], pred + p.dt * k3[1])
    return (
        prey + p.dt / 6 * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0]),
        pred + p.dt / 6 * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1]),
    )


def region_a(rows: int, cols: int, p: EcologyParams) -> NDArray[np.bool_]:
    """Boolean ``[rows, cols]`` mask of the prey region."""
    if p.pattern == "halves":
        return np.broadcast_to(np.arange(cols) < cols / 2, (rows, cols)).copy()
    r, c = np.meshgrid(np.arange(rows), np.arange(cols), indexing="ij")
    return np.asarray(((r // p.cell + c // p.cell) % 2) == 0, dtype=np.bool_)


@register
class EcologyField(VectorMode):
    name = "ecology_field"
    Params = EcologyParams

    def frame(
        self, mv: MV, t: int, rng: np.random.Generator, params: ModeParams, state: State
    ) -> MV:
        assert isinstance(params, EcologyParams)
        eq_prey, eq_pred = params.gamma / params.delta, params.alpha / params.beta
        prey, pred = state.get("pop", (params.prey0 * eq_prey, params.pred0 * eq_pred))
        gain_a = min(prey / eq_prey, params.max_gain)
        gain_b = min(pred / eq_pred, params.max_gain)
        state["pop"] = step(prey, pred, params)
        gain = np.where(region_a(mv.shape[0], mv.shape[1], params), gain_a, gain_b)
        return np.asarray(mv * gain[..., None], dtype=np.float32)

    def idle(self, mv: MV, t: int, params: ModeParams, state: State) -> None:
        state.clear()
