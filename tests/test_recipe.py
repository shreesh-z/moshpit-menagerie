from __future__ import annotations

from moshpit_menagerie.core.recipe import InputRef, Recipe, Step


def test_toml_roundtrip() -> None:
    recipe = Recipe(
        seed=42,
        steps=[Step("bloom", {"repeats": 5, "regions": [[1.0, 2.5]]}), Step("stutter", {})],
        inputs=[InputRef("input", "/x/a.mp4", "abc")],
        codec="hevc",
        quality=18,
        tools={"ffmpeg": "v1"},
    )
    again = Recipe.from_toml(recipe.to_toml())
    assert again == recipe
    assert again.main_input().path == "/x/a.mp4"


def test_meta_roundtrip_with_numpy_values_and_nested_lists() -> None:
    import numpy as np

    recipe = Recipe(
        seed=1,
        steps=[Step("bloom", {})],
        meta={"generator": "x", "series": [np.float64(0.5), 1.0], "matrix": [[0.5, 0.5], [1, 0]],
               "r_end": None, "n": np.int64(3)},
    )  # fmt: skip
    again = Recipe.from_toml(recipe.to_toml())
    assert again.meta == {
        "generator": "x",
        "series": [0.5, 1.0],
        "matrix": [[0.5, 0.5], [1, 0]],
        "n": 3,
    }
    assert Recipe.from_toml(Recipe(1, [Step("bloom", {})]).to_toml()).meta == {}
