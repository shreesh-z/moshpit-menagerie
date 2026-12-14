"""Vector modes are pure numpy functions, so they are tested without ffedit."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from moshpit_menagerie.modes.base import all_modes, get_mode
from moshpit_menagerie.modes.vector.base import HALF_PEL, StepRunner, VectorMode
from moshpit_menagerie.modes.vector.ecology_field import EcologyParams
from moshpit_menagerie.modes.vector.noise_flow import NoiseFlow, NoiseFlowParams

ROWS, COLS = 12, 16


def run_mode(name: str, mv: np.ndarray, params: dict[str, Any] | None = None, t: int = 0,
             state: dict[str, Any] | None = None, seed: int = 0) -> np.ndarray:  # fmt: skip
    mode = get_mode(name)
    assert isinstance(mode, VectorMode)
    p = mode.Params.from_dict(params or {})
    return mode.frame(mv.astype(np.float32), t, np.random.default_rng(seed), p,
                      state if state is not None else {})  # fmt: skip


def random_mv(seed: int = 1) -> np.ndarray:
    return np.random.default_rng(seed).integers(-40, 40, (ROWS, COLS, 2)).astype(np.float32)


def test_registry_lists_vector_modes() -> None:
    names = {m.name for m in all_modes() if m.category == "vector"}
    assert names == {"sink_rise", "drift", "viscous", "inertia", "vortex", "noise_flow",
                     "mirror", "quantize", "ecology_field"}  # fmt: skip


def test_sink_rise() -> None:
    mv = random_mv()
    out = run_mode("sink_rise", mv, {"axis": "y", "scale": 0.0})
    assert (out[..., 1] == 0).all() and np.array_equal(out[..., 0], mv[..., 0])
    both = run_mode("sink_rise", mv, {"axis": "both", "scale": 2.0})
    assert np.allclose(both, mv * 2)


def test_drift_is_in_pixels_not_half_pels() -> None:
    out = run_mode("drift", np.zeros((ROWS, COLS, 2)), {"dx": 3.0, "dy": -1.0})
    assert (out[..., 0] == 3 * HALF_PEL).all() and (out[..., 1] == -1 * HALF_PEL).all()


def test_viscous_window_and_ema() -> None:
    state: dict[str, Any] = {}
    frames = [np.full((ROWS, COLS, 2), v, np.float32) for v in (0, 10, 20)]
    outs = [run_mode("viscous", f, {"window": 2}, state=state) for f in frames]
    assert [o[0, 0, 0] for o in outs] == [0.0, 5.0, 15.0]
    state = {}
    outs = [run_mode("viscous", f, {"kind": "ema", "alpha": 0.5}, state=state) for f in frames]
    assert [o[0, 0, 0] for o in outs] == [0.0, 5.0, 12.5]


def test_inertia_follows_the_recurrence() -> None:
    state: dict[str, Any] = {}
    a = run_mode("inertia", np.zeros((ROWS, COLS, 2)), {"beta": 0.75}, state=state)
    b = run_mode("inertia", np.full((ROWS, COLS, 2), 8.0), {"beta": 0.75}, state=state)
    assert a.max() == 0 and np.allclose(b, 0.25 * 8.0)


def test_vortex_rotation_is_tangential_and_source_is_radial() -> None:
    zero = np.zeros((ROWS, COLS, 2))
    params = {"cx": 0.5, "cy": 0.5, "strength": 5.0, "falloff": 0.0}
    rot = run_mode("vortex", zero, {**params, "type": "rotation"})
    src = run_mode("vortex", zero, {**params, "type": "source"})
    ys, xs = np.mgrid[0:ROWS, 0:COLS]
    rx = ((xs + 0.5) / COLS - 0.5) * (COLS / ROWS)
    ry = (ys + 0.5) / ROWS - 0.5
    radial = np.stack([rx, ry], -1)
    assert np.abs((rot * radial).sum(-1)).max() < 1e-3  # perpendicular to the radius
    assert ((src * radial).sum(-1) > 0).all()  # pointing away from the centre
    sink = run_mode("vortex", zero, {**params, "type": "sink"})
    assert np.allclose(sink, -src, atol=1e-4)
    assert np.hypot(*np.moveaxis(src, -1, 0)).max() == pytest.approx(5 * HALF_PEL, rel=1e-3)


def test_vortex_types_all_run() -> None:
    for kind in ("rotation", "source", "sink", "saddle", "dipole"):
        out = run_mode("vortex", np.zeros((ROWS, COLS, 2)), {"type": kind})
        assert out.shape == (ROWS, COLS, 2) and np.isfinite(out).all() and out.any()


def test_noise_flow_is_divergence_free_and_seeded() -> None:
    params = NoiseFlowParams(scale=2.0, amplitude=6.0)
    waves = np.random.default_rng(4).uniform(0, 2 * np.pi, (6, 3))
    n = 96
    field = NoiseFlow.curl(params, waves, 3, n, n)
    h = 1.0 / n
    div = np.gradient(field[..., 0], h, axis=1) + np.gradient(field[..., 1], h, axis=0)
    curl = np.gradient(field[..., 1], h, axis=1) - np.gradient(field[..., 0], h, axis=0)
    assert np.abs(div[2:-2, 2:-2]).mean() < 0.02 * np.abs(curl[2:-2, 2:-2]).mean()
    zero = np.zeros((ROWS, COLS, 2))
    assert np.array_equal(
        run_mode("noise_flow", zero, seed=1), run_mode("noise_flow", zero, seed=1)
    )
    assert not np.array_equal(
        run_mode("noise_flow", zero, seed=1), run_mode("noise_flow", zero, seed=2)
    )


def test_mirror_makes_the_field_symmetric() -> None:
    mv = random_mv()
    lr = run_mode("mirror", mv, {"symmetry": "lr"})
    assert np.allclose(lr[:, ::-1, 0], -lr[:, :, 0]) and np.allclose(lr[:, ::-1, 1], lr[:, :, 1])
    assert np.array_equal(lr[:, : COLS // 2], mv[:, : COLS // 2])
    right = run_mode("mirror", mv, {"symmetry": "lr", "use_second": True})
    assert np.array_equal(right[:, COLS // 2 :], mv[:, COLS // 2 :])
    assert np.allclose(right[:, ::-1, 0], -right[:, :, 0])
    tb = run_mode("mirror", mv, {"symmetry": "tb", "flip_vectors": False})
    assert np.array_equal(tb[::-1], tb)
    quad = run_mode("mirror", mv, {"symmetry": "quad"})
    assert np.allclose(quad[::-1, ::-1], quad * np.array([-1, -1]))


def test_quantize_snaps_angles_and_keeps_length() -> None:
    mv = random_mv()
    out = run_mode("quantize", mv, {"n_dirs": 4})
    angle = np.arctan2(out[..., 1], out[..., 0])
    assert np.allclose(np.sin(angle * 4), 0, atol=1e-4)  # multiples of 90 degrees
    assert np.allclose(
        np.hypot(out[..., 0], out[..., 1]), np.hypot(mv[..., 0], mv[..., 1]), atol=1e-3
    )
    stepped = run_mode("quantize", mv, {"n_dirs": 8, "mag_step": 2.0})
    mags = np.hypot(stepped[..., 0], stepped[..., 1]) / (2.0 * HALF_PEL)
    assert np.allclose(mags, np.round(mags), atol=1e-3)


def test_ecology_oscillates_and_is_deterministic() -> None:
    mv = np.ones((ROWS, COLS, 2), np.float32)
    state: dict[str, Any] = {}
    gains = []
    for t in range(600):
        out = run_mode("ecology_field", mv, {"dt": 0.05}, t=t, state=state)
        gains.append((out[0, 0, 0], out[0, -1, 0]))  # prey half, predator half
    prey, pred = np.array(gains).T
    assert prey.max() > 1.3 and prey.min() < 0.8 and pred.max() > 1.1
    assert prey.argmax() != pred.argmax()  # predators peak after the prey, not in lock-step
    assert EcologyParams().prey0 == 1.6


def sample_steps() -> list[dict[str, Any]]:
    return [{"mode": "noise_flow", "params": {}}, {"mode": "viscous", "params": {"window": 3}}]


def run_runner(seed: int, steps: list[dict[str, Any]] | None = None) -> list[np.ndarray]:
    runner = StepRunner(steps or sample_steps(), seed, 25.0)
    vec = np.zeros((ROWS, COLS, 2), np.int16)
    valid = np.ones((ROWS, COLS), bool)
    return [runner.process(vec, valid, t, (6, 6)) for t in range(10)]


def test_step_runner_is_deterministic_per_seed() -> None:
    a, b, c = run_runner(5), run_runner(5), run_runner(6)
    assert all(np.array_equal(x, y) for x, y in zip(a, b, strict=True))
    assert not all(np.array_equal(x, y) for x, y in zip(a, c, strict=True))


def test_step_runner_respects_valid_mask_fcode_and_regions() -> None:
    steps = [{"mode": "drift", "params": {"dx": 60.0, "regions": ["0.2:0.4"]}}]
    runner = StepRunner(steps, 0, 10.0)
    vec = np.zeros((ROWS, COLS, 2), np.int16)
    valid = np.ones((ROWS, COLS), bool)
    valid[0, 0] = False
    inside = runner.process(vec, valid, 3, (1, 1))  # t=0.3 s: active; f_code 1 -> max 31
    assert inside[1, 1, 0] == 31 and inside[0, 0, 0] == 0
    assert (runner.process(vec, valid, 0, (6, 6)) == 0).all()  # t=0.0 s: outside the region
    assert (runner.process(vec, valid, 5, (6, 6)) == 0).all()  # t=0.5 s: outside


def test_unknown_vector_mode_is_a_clear_error() -> None:
    with pytest.raises(Exception, match="Unknown mode|not a vector mode"):
        StepRunner([{"mode": "bloom", "params": {}}], 0, 25.0)
