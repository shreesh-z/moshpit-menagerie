"""Randomizers return recipes and never render; same seed => same recipe => same bytes."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core import pipeline
from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.core.recipe import Recipe, Step
from moshpit_menagerie.modes import random as rnd
from moshpit_menagerie.modes.base import ParamError, all_modes, get_mode, param_specs
from moshpit_menagerie.modes.random.logistic_chaos import logistic_series
from moshpit_menagerie.modes.random.markov_schedule import build_matrix
from moshpit_menagerie.modes.random.predator_prey import WHICH, lotka_volterra, normalise
from moshpit_menagerie.modes.random.sampling import (
    candidate_modes,
    numeric_specs,
    sample_params,
    sample_value,
)
from moshpit_menagerie.modes.transfer.base import WarpMode

DURATION = 4.0


@pytest.fixture
def clip(clip_a: Path) -> Path:
    return clip_a


def validates(recipe: Recipe) -> None:
    """Every step must pass the mode's own validation (ranges, choices, types)."""
    for step in recipe.steps:
        get_mode(step.mode).Params.from_dict(step.params)


# ------------------------------------------------------------------ sampling


def test_sampling_always_consumes_two_random_numbers_per_parameter() -> None:
    spec = next(s for s in param_specs(get_mode("bloom").Params) if s.name == "repeats")
    for wildness in (0.0, 0.5, 1.0):
        rng = np.random.default_rng(1)
        sample_value(spec, rng, wildness)
        assert rng.random() == np.random.default_rng(1).random(3)[2]


def test_every_sampled_parameter_set_is_valid_for_every_mode() -> None:
    for mode in all_modes():
        for seed in range(25):
            for wildness in (0.0, 0.5, 1.0):
                params = sample_params(mode, np.random.default_rng(seed), wildness, files="x.mp4")
                mode.Params.from_dict(params)  # raises if out of range or the wrong type


def test_wildness_zero_gives_defaults_and_one_reaches_the_range() -> None:
    mode = get_mode("bloom")
    defaults = {s.name: s.default for s in param_specs(mode.Params) if s.name != "regions"}
    assert sample_params(mode, np.random.default_rng(3), 0.0) == defaults
    values = [sample_params(mode, np.random.default_rng(s), 1.0)["repeats"] for s in range(200)]
    assert min(values) < 60 and max(values) > 440  # spans the declared 1..500


def test_candidates_need_a_partner_for_two_clip_modes() -> None:
    names = {m.name for m in candidate_modes(("classic", "vector", "transfer"), None)}
    assert not names & {"cross_mosh", "splice_swap", "transfer", "flow_transfer", "flow_warp"}
    with_partner = {m.name for m in candidate_modes(("classic", "transfer"), "b.mp4")}
    assert {"cross_mosh", "transfer", "flow_transfer"} <= with_partner
    with pytest.raises(ParamError, match="No modes"):
        candidate_modes(("transfer",), None)


# ---------------------------------------------------------------- chaos dice


def test_dice_same_seed_same_recipe_different_seed_different(clip: Path) -> None:
    a = rnd.chaos_dice(clip, 11, duration=DURATION)
    b = rnd.chaos_dice(clip, 11, duration=DURATION)
    c = rnd.chaos_dice(clip, 12, duration=DURATION)
    assert a.to_toml() == b.to_toml() != c.to_toml()
    assert Recipe.from_toml(a.to_toml()) == a


def test_dice_picks_one_to_three_distinct_valid_modes(clip: Path) -> None:
    counts = set()
    for seed in range(60):
        recipe = rnd.chaos_dice(clip, seed, duration=DURATION)
        names = [s.mode for s in recipe.steps]
        counts.add(len(names))
        assert 1 <= len(names) <= 3 and len(set(names)) == len(names)
        validates(recipe)
    assert counts == {1, 2, 3}
    assert len(rnd.chaos_dice(clip, 0, n_modes=2).steps) == 2


def test_dice_regions_stay_inside_the_clip(clip: Path) -> None:
    seen = 0
    for seed in range(40):
        for step in rnd.chaos_dice(clip, seed, duration=DURATION, regions=True).steps:
            for start, end in step.params["regions"]:
                assert 0 <= start < end <= DURATION
                seen += 1
    assert seen > 10


def test_dice_with_partner_can_use_two_clip_modes_and_hashes_it(clip: Path, clip_b: Path) -> None:
    modes = set()
    for seed in range(80):
        recipe = rnd.chaos_dice(clip, seed, partner=str(clip_b), categories=("classic", "transfer"),
                                n_modes=1)  # fmt: skip
        modes.add(recipe.steps[0].mode)
        if get_mode(recipe.steps[0].mode).name in {"cross_mosh", "transfer"}:
            assert len(recipe.inputs) == 2 and recipe.inputs[1].path == str(clip_b.resolve())
    assert {"cross_mosh", "transfer", "flow_transfer"} <= modes


def test_a_rolled_warp_is_alone(clip: Path, clip_b: Path) -> None:
    for seed in range(300):
        recipe = rnd.chaos_dice(clip, seed, partner=str(clip_b), categories=("transfer",))
        if any(isinstance(get_mode(s.mode), WarpMode) for s in recipe.steps):
            assert [s.mode for s in recipe.steps] == ["flow_warp"]
            return
    pytest.fail("never rolled flow_warp")


# ------------------------------------------------------------------- markov


def test_matrix_validation() -> None:
    states = ["a", "b"]
    assert np.allclose(build_matrix(states, None, 0.3), [[0.3, 0.7], [0.7, 0.3]])
    assert np.allclose(build_matrix(states, {"a": {"b": 2}, "b": {"a": 1, "b": 1}}),
                       [[0, 1], [0.5, 0.5]])  # fmt: skip
    with pytest.raises(ParamError, match="sums to zero"):
        build_matrix(states, {"a": {"b": 1}})
    with pytest.raises(ParamError, match="unknown states"):
        build_matrix(states, {"a": {"zzz": 1}})
    with pytest.raises(ParamError, match="negative"):
        build_matrix(states, [[1, -1], [1, 1]])
    with pytest.raises(ParamError, match="2x2"):
        build_matrix(states, [[1, 1, 1]])


def test_markov_segments_tile_the_clip_and_follow_a_deterministic_matrix(clip: Path) -> None:
    recipe = rnd.markov_schedule(
        clip, 5, duration=DURATION, modes=["bloom", "stutter"], include_clean=False, n_segments=6,
        matrix={"bloom": {"stutter": 1.0}, "stutter": {"bloom": 1.0}}, start="bloom",
    )  # fmt: skip
    assert [s.mode for s in recipe.steps] == ["bloom", "stutter"] * 3
    assert recipe.meta["path"] == ["bloom", "stutter"] * 3
    regions = [s.params["regions"][0] for s in recipe.steps]
    assert regions[0][0] == 0.0 and abs(regions[-1][1] - DURATION) < 0.02
    for (_, end), (start, _) in zip(regions, regions[1:], strict=False):
        assert abs(end - start) < 0.02  # contiguous
    validates(recipe)


def test_markov_clean_state_leaves_gaps_and_stickiness_one_never_moves(clip: Path) -> None:
    stuck = rnd.markov_schedule(clip, 1, duration=DURATION, modes=["bloom", "stutter"],
                                include_clean=False, stickiness=1.0, n_segments=10)  # fmt: skip
    assert len({s.mode for s in stuck.steps}) == 1
    gappy = rnd.markov_schedule(clip, 2, duration=DURATION, modes=["bloom"], n_segments=40,
                                include_clean=True, stickiness=0.5)  # fmt: skip
    assert 0 < len(gappy.steps) < 40 and "clean" in gappy.meta["path"]


def test_markov_long_run_matches_the_stationary_distribution(clip: Path) -> None:
    matrix = {"bloom": {"bloom": 0.9, "stutter": 0.1}, "stutter": {"bloom": 0.5, "stutter": 0.5}}
    recipe = rnd.markov_schedule(clip, 9, duration=DURATION, modes=["bloom", "stutter"],
                                 include_clean=False, matrix=matrix, n_segments=1500)  # fmt: skip
    share = recipe.meta["path"].count("bloom") / 1500
    assert abs(share - 5 / 6) < 0.04  # stationary distribution of this chain is (5/6, 1/6)


def test_markov_rejects_bad_start_and_names(clip: Path) -> None:
    with pytest.raises(ParamError, match="start"):
        rnd.markov_schedule(clip, 0, duration=DURATION, modes=["bloom"], start="melt")
    with pytest.raises(ParamError, match="Unknown mode"):
        rnd.markov_schedule(clip, 0, duration=DURATION, modes=["blooom"])


# ------------------------------------------------------------------ logistic


def test_logistic_regimes() -> None:
    fixed = logistic_series(200, 2.8, burn_in=200)
    assert abs(fixed[-1] - (1 - 1 / 2.8)) < 1e-6  # order: a fixed point
    two = logistic_series(100, 3.2, burn_in=500)
    assert abs(two[-1] - two[-3]) < 1e-6 and abs(two[-1] - two[-2]) > 0.2  # period 2
    four = logistic_series(100, 3.5, burn_in=500)
    assert abs(four[-1] - four[-5]) < 1e-6 and abs(four[-1] - four[-3]) > 0.05  # period 4


def test_logistic_chaos_is_sensitive_and_order_is_not() -> None:
    for r, diverges in ((3.9, True), (2.8, False)):
        a = logistic_series(80, r, x0=0.4)
        b = logistic_series(80, r, x0=0.4 + 1e-6)
        gap = float(np.max(np.abs(a[-20:] - b[-20:])))  # any disagreement late in the run
        assert (gap > 0.2) is diverges


def test_logistic_sweep_matches_a_manual_iteration() -> None:
    series = logistic_series(5, 3.0, r_end=3.8, x0=0.3)
    x, expected = 0.3, []
    for r in np.linspace(3.0, 3.8, 5):
        x = r * x * (1 - x)
        expected.append(x)
    assert np.allclose(series, expected)
    with pytest.raises(ParamError):
        logistic_series(3, 3.5, x0=1.0)


def test_logistic_recipe_maps_intensity_to_the_parameter_range(clip: Path) -> None:
    recipe = rnd.logistic_chaos(clip, 0, duration=DURATION, mode="drift", r=3.9, n_slices=20,
                                depth=0.3, threshold=0.25)  # fmt: skip
    series = recipe.meta["series"]
    assert len(series) == 20 and recipe.meta["param"] == "dx" and recipe.meta["cap"] is None
    kept = [v for v in series if v >= 0.25]
    assert len(recipe.steps) == len(kept) < 20  # clean slices were dropped
    spec = {s.name: s for s in numeric_specs(get_mode("drift"))}["dx"]
    lo, hi = spec.range.lo, spec.range.hi
    # steps are listed latest slice first (see envelope_recipe), so compare in reverse
    for v, step in zip(kept, reversed(recipe.steps), strict=True):
        expected = lo + v * 0.3 * (hi - lo)  # lo + intensity * depth * (hi - lo)
        assert abs(step.params["dx"] - expected) <= 0.01 * (hi - lo)
    validates(recipe)


def test_growth_parameters_are_capped_to_the_slice_length(clip: Path) -> None:
    fps = float(probe(clip).fps)
    for make in (rnd.logistic_chaos, rnd.predator_prey):
        recipe = make(clip, 0, duration=DURATION, mode="bloom", n_slices=8, threshold=0.0)
        slice_frames = DURATION / 8 * fps
        assert recipe.meta["cap"] == round(slice_frames)
        repeats = [step.params["repeats"] for step in recipe.steps]
        assert max(repeats) <= recipe.meta["cap"] and min(repeats) >= 1
        assert max(repeats) > 0.5 * recipe.meta["cap"]  # depth does not tame capped parameters
        # a bigger allowance raises the cap; bloom's own range (500) is still the ceiling
        more = make(clip, 0, duration=DURATION, mode="bloom", n_slices=8, max_growth=3.0)
        assert more.meta["cap"] == round(3 * slice_frames)


def test_bloom_slices_start_at_the_first_frame(clip: Path) -> None:
    recipe = rnd.logistic_chaos(clip, 0, duration=DURATION, mode="bloom", threshold=0.0)
    assert all(step.params["frame_index"] == 0 for step in recipe.steps)


def test_a_capped_roll_cannot_blow_the_clip_up(clip: Path) -> None:
    recipe = rnd.logistic_chaos(clip, 0, duration=DURATION, mode="bloom", threshold=0.0)
    added = sum(step.params["repeats"] for step in recipe.steps)
    assert added <= DURATION * float(probe(clip).fps)  # at most one extra copy of the clip


def test_time_sliced_steps_run_latest_first(clip: Path) -> None:
    # frame modes lengthen the clip: an earlier step would shift every later region
    for recipe in (
        rnd.logistic_chaos(clip, 0, duration=DURATION, n_slices=20, threshold=0.0),
        rnd.predator_prey(clip, 0, duration=DURATION, n_slices=20, threshold=0.0),
    ):
        starts = [step.params["regions"][0][0] for step in recipe.steps]
        assert len(starts) > 1 and starts == sorted(starts, reverse=True)


def test_logistic_errors_are_readable(clip: Path) -> None:
    with pytest.raises(ParamError, match="between 2.5 and 4.0"):
        rnd.logistic_chaos(clip, 0, duration=DURATION, r=4.5)
    with pytest.raises(ParamError, match="no default intensity parameter"):
        rnd.logistic_chaos(clip, 0, duration=DURATION, mode="mirror")
    with pytest.raises(ParamError, match="cannot be time-sliced"):
        rnd.logistic_chaos(clip, 0, duration=DURATION, mode="flow_warp")


# -------------------------------------------------------------- predator/prey


def test_lotka_volterra_conserves_its_invariant_and_oscillates() -> None:
    prey, pred = lotka_volterra(400, 1.0, 1.0, 1.0, 1.0, 1.6, 0.7, 0.05)
    invariant = (
        prey - np.log(prey) + pred - np.log(pred)
    )  # delta*x - gamma*ln x + beta*y - alpha*ln y
    assert invariant.max() - invariant.min() < 1e-4  # RK4 keeps the orbit closed
    peaks = np.flatnonzero((prey[1:-1] > prey[:-2]) & (prey[1:-1] > prey[2:]))
    assert len(peaks) >= 2 and prey.max() > 1.5 > 0.7 > prey.min()


def test_predator_peaks_lag_the_prey_peaks() -> None:
    prey, pred = lotka_volterra(300, 1.0, 1.0, 1.0, 1.0, 1.6, 0.7, 0.05)
    peak = int(np.argmax(prey[:120]))
    assert int(np.argmax(pred[: 120 + 40])) > peak or peak == 0


def test_normalise_and_which(clip: Path) -> None:
    assert normalise(np.array([2.0, 4.0, 6.0])).tolist() == [0.0, 0.5, 1.0]
    assert normalise(np.full(3, 7.0)).tolist() == [0.5] * 3
    for which in WHICH:
        recipe = rnd.predator_prey(
            clip, 0, duration=DURATION, which=which, mode="drift", n_slices=30
        )
        series = recipe.meta["series"]
        assert min(series) == 0.0 and max(series) == 1.0
        assert 0 < len(recipe.steps) < 30  # boom (steps) and bust (clean)
        validates(recipe)
    with pytest.raises(ParamError, match="which"):
        rnd.predator_prey(clip, 0, duration=DURATION, which="plankton")
    with pytest.raises(ParamError, match="positive"):
        rnd.predator_prey(clip, 0, duration=DURATION, dt=0.0)


def test_predator_prey_is_seed_independent_but_recorded(clip: Path) -> None:
    a = rnd.predator_prey(clip, 1, duration=DURATION)
    b = rnd.predator_prey(clip, 2, duration=DURATION)
    assert a.meta["series"] == b.meta["series"] and a.seed != b.seed  # physics, not dice


# -------------------------------------------------------------------- mutate


def drift_recipe(clip: Path) -> Recipe:
    return pipeline.make_recipe(clip, [Step("drift", {"dx": 2.0, "dy": 0.0})], seed=4)


def test_mutate_zero_sigma_keeps_params_but_redraws_the_seed(clip: Path) -> None:
    parent = drift_recipe(clip)
    child = rnd.mutate(parent, 1, sigma=0.0, p_swap=0.0)
    assert child.steps == parent.steps and child.seed != parent.seed
    assert child.meta["generator"] == "mutate" and child.meta["parent_seed"] == 4


def test_mutation_jitter_has_the_requested_spread_and_stays_in_range(clip: Path) -> None:
    parent = drift_recipe(clip)
    dx = [rnd.mutate(parent, s, sigma=0.1, p_swap=0.0).steps[0].params["dx"] for s in range(400)]
    spec = next(s for s in param_specs(get_mode("drift").Params) if s.name == "dx")
    assert spec.range is not None
    span = spec.range.hi - spec.range.lo
    assert abs(np.mean(dx) - 2.0) < 1.5 and abs(np.std(dx) - 0.1 * span) < 0.15 * 0.1 * span * 2
    assert all(spec.range.lo <= v <= spec.range.hi for v in dx)
    wild = [rnd.mutate(parent, s, sigma=1.0, p_swap=0.0).steps[0].params["dx"] for s in range(200)]
    assert all(spec.range.lo <= v <= spec.range.hi for v in wild)  # clipped, never out of range


def test_mutation_swaps_modes_and_keeps_regions(clip: Path) -> None:
    parent = pipeline.make_recipe(clip, [Step("bloom", {"regions": [[1.0, 2.0]]})], seed=0)
    swapped = [rnd.mutate(parent, s, p_swap=1.0).steps[0] for s in range(30)]
    assert all(s.mode != "bloom" for s in swapped)
    assert all(s.params["regions"] == [[1.0, 2.0]] for s in swapped)
    assert len({s.mode for s in swapped}) > 3
    for s in swapped:
        get_mode(s.mode).Params.from_dict(s.params)


def test_a_warp_step_only_has_its_parameters_mutated(clip: Path, clip_b: Path) -> None:
    parent = pipeline.make_recipe(clip, [Step("flow_warp", {"source": str(clip_b)})], seed=0)
    child = rnd.mutate(parent, 3, sigma=0.3, p_swap=1.0)
    assert [s.mode for s in child.steps] == ["flow_warp"]
    assert child.steps[0].params["source"] == str(clip_b)
    assert child.steps[0].params != parent.steps[0].params


def test_mutants_are_distinct_deterministic_and_do_not_rehash_inputs(
    clip: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent = drift_recipe(clip)

    def boom(path: Path) -> str:
        raise AssertionError("the input should not be hashed again")

    monkeypatch.setattr(pipeline, "full_sha256", boom)
    four = rnd.mutants(parent, 4, seed=8)
    again = rnd.mutants(parent, 4, seed=8)
    assert [m.to_toml() for m in four] == [m.to_toml() for m in again]
    assert len({m.to_toml() for m in four}) == 4
    assert all(m.inputs == parent.inputs for m in four)


def test_mutating_a_markov_recipe_keeps_the_timeline(clip: Path) -> None:
    parent = rnd.markov_schedule(clip, 3, duration=DURATION, n_segments=5, include_clean=False)
    child = rnd.mutate(parent, 1, p_swap=0.0)
    assert [s.params["regions"] for s in child.steps] == [s.params["regions"] for s in parent.steps]
    assert child.meta["path"] == parent.meta["path"]


# ----------------------------------------- same seed => byte-identical bitstream


def render_bytes(recipe: Recipe, tmp_path: Path, name: str) -> bytes:
    keep = tmp_path / f"{name}.m4v"
    pipeline.execute(recipe, tmp_path / f"{name}.mp4", keep_m4v=keep)
    return keep.read_bytes()


def classic_recipes(clip: Path) -> dict[str, Recipe]:
    return {
        "dice": rnd.chaos_dice(
            clip, 21, duration=DURATION, categories=("classic",), n_modes=3, regions=True
        ),  # fmt: skip
        "markov": rnd.markov_schedule(
            clip, 22, duration=DURATION, modes=["bloom", "stutter", "pulse"], n_segments=6
        ),  # fmt: skip
        "logistic": rnd.logistic_chaos(clip, 23, duration=DURATION, mode="bloom", n_slices=10),
        "predator_prey": rnd.predator_prey(clip, 24, duration=DURATION, mode="hold_and_bleed"),
        "mutate": rnd.mutate(rnd.chaos_dice(clip, 25, categories=("classic",)), 26, sigma=0.3),
    }


def test_same_seed_gives_byte_identical_m4v_for_every_classic_randomizer(
    clip_a: Path, tmp_path: Path
) -> None:
    cfg.set_value("gpu_backend", "cpu")
    first, second = classic_recipes(clip_a), classic_recipes(clip_a)
    for name, recipe in first.items():
        a = render_bytes(recipe, tmp_path, f"{name}_1")
        b = render_bytes(second[name], tmp_path, f"{name}_2")
        assert a == b, name
        # ... and a recipe saved to disk and loaded again renders the same bytes
        path = tmp_path / f"{name}.toml"
        recipe.save(path)
        assert render_bytes(Recipe.load(path), tmp_path, f"{name}_3") == a, name


def test_different_seed_gives_a_different_bitstream(clip_a: Path, tmp_path: Path) -> None:
    cfg.set_value("gpu_backend", "cpu")
    one = rnd.chaos_dice(clip_a, 31, categories=("classic",), n_modes=1)
    two = rnd.chaos_dice(clip_a, 32, categories=("classic",), n_modes=1)
    assert render_bytes(one, tmp_path, "s1") != render_bytes(two, tmp_path, "s2")


@pytest.mark.ffglitch
def test_same_seed_gives_byte_identical_m4v_with_vector_modes(
    clip_a: Path, ffglitch_dir: str, tmp_path: Path
) -> None:
    cfg.set_value("gpu_backend", "cpu")
    cfg.set_value("ffglitch_dir", ffglitch_dir)
    makers = {
        "dice": lambda: rnd.chaos_dice(
            clip_a, 41, duration=DURATION, categories=("vector",), n_modes=3
        ),
        "logistic": lambda: rnd.logistic_chaos(
            clip_a, 42, duration=DURATION, mode="noise_flow", n_slices=8
        ),  # fmt: skip
        "predator_prey": lambda: rnd.predator_prey(clip_a, 43, duration=DURATION, mode="drift"),
        "markov": lambda: rnd.markov_schedule(
            clip_a, 44, duration=DURATION, n_segments=5, modes=["noise_flow", "vortex", "bloom"]
        ),  # fmt: skip
    }
    for name, make in makers.items():
        assert render_bytes(make(), tmp_path, f"{name}_1") == render_bytes(
            make(), tmp_path, f"{name}_2"
        ), name


def test_a_randomizer_never_renders_anything(
    clip: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*a: object, **k: object) -> None:
        raise AssertionError("randomizers must only return recipes")

    monkeypatch.setattr(pipeline, "execute", forbidden)
    monkeypatch.setattr("moshpit_menagerie.core.rawvideo.iter_frames", forbidden)
    rnd.chaos_dice(clip, 1, duration=DURATION)
    rnd.markov_schedule(clip, 1, duration=DURATION)
    rnd.logistic_chaos(clip, 1, duration=DURATION)
    rnd.predator_prey(clip, 1, duration=DURATION)
    rnd.mutate(rnd.chaos_dice(clip, 1), 2)
