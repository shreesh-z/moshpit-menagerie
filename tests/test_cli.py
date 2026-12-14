from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from moshpit_menagerie.cli import app
from moshpit_menagerie.core.recipe import Recipe

runner = CliRunner()


def test_config_set_get() -> None:
    assert runner.invoke(app, ["config", "set", "gpu_backend", "cpu"]).exit_code == 0
    result = runner.invoke(app, ["config", "get", "gpu_backend"])
    assert result.stdout.strip() == "cpu"


def test_config_bad_key_exits_nonzero() -> None:
    result = runner.invoke(app, ["config", "get", "nope"])
    assert result.exit_code == 1 and "Unknown config key" in result.stdout


def test_doctor_runs_without_ffglitch() -> None:
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.stdout
    assert "ffgac" in result.stdout and "Selected GPU backend" in result.stdout


def test_random_commands_write_recipes(clip_a: Path, tmp_path: Path) -> None:
    for args in (
        ["dice", "--seed", "5"],
        ["markov", "--seed", "5", "--segments", "4"],
        ["logistic", "--seed", "5", "--r", "3.7", "--slices", "6"],
        ["predator-prey", "--seed", "5", "--slices", "6"],
    ):
        target = tmp_path / f"{args[0]}.toml"
        result = runner.invoke(app, ["random", args[0], str(clip_a), "-o", str(target), *args[1:]])
        assert result.exit_code == 0, result.stdout
        assert Recipe.load(target).seed == 5
    mutate = ["random", "mutate", str(tmp_path / "dice.toml"), "-o", str(tmp_path / "m.toml")]
    result = runner.invoke(app, [*mutate, "--count", "3", "--seed", "1"])
    assert result.exit_code == 0 and all((tmp_path / f"m.{i}.toml").is_file() for i in (1, 2, 3))
    bad = ["random", "logistic", str(clip_a), "-o", str(tmp_path / "b.toml"), "--mode", "mirror"]
    result = runner.invoke(app, bad)
    assert result.exit_code == 1 and "intensity parameter" in result.stdout
