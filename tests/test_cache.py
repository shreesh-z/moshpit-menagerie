"""Cache size/clear/prune, the cleanup policy, and the ``cache`` CLI commands."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from moshpit_menagerie.cli import app
from moshpit_menagerie.core import cache
from moshpit_menagerie.core import config as cfg

runner = CliRunner()
DAY = 86400


@pytest.fixture
def root(tmp_path: Path) -> Path:
    cfg.set_value("cache_dir", str(tmp_path / "cache"))
    return tmp_path / "cache"


def put(root: Path, kind: str, name: str, size: int, age_days: float = 0) -> Path:
    path = root / kind / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    stamp = time.time() - age_days * DAY
    os.utime(path, (stamp, stamp))
    return path


def test_size_and_clear_only_touch_the_known_folders(root: Path) -> None:
    put(root, "previews", "a.mp4", 100)
    put(root, "normalized", "b.m4v", 50)
    stranger = root / "notes.txt"
    stranger.write_text("not ours")
    assert cache.cache_size() == 150 and len(cache.cache_files()) == 2
    result = cache.clear_cache()
    assert (result.removed, result.freed) == (2, 150)
    assert cache.cache_size() == 0 and stranger.exists()


def test_prune_by_size_removes_the_least_recently_used_first(root: Path) -> None:
    oldest = put(root, "previews", "old", 100, age_days=3)
    middle = put(root, "previews", "mid", 100, age_days=2)
    newest = put(root, "previews", "new", 100, age_days=1)
    result = cache.prune(max_bytes=150)
    assert (result.removed, result.freed, result.remaining) == (2, 200, 100)
    assert not oldest.exists() and not middle.exists() and newest.exists()


def test_prune_by_age_ignores_size(root: Path) -> None:
    stale = put(root, "thumbs", "stale", 10, age_days=40)
    fresh = put(root, "thumbs", "fresh", 10, age_days=1)
    result = cache.prune(max_bytes=None, max_age_days=30)
    assert result.removed == 1 and not stale.exists() and fresh.exists()


def test_prune_under_the_limit_removes_nothing(root: Path) -> None:
    put(root, "previews", "a", 100)
    assert cache.prune(max_bytes=1000).removed == 0


def test_using_a_cached_file_makes_it_recent(root: Path) -> None:
    path = put(root, "previews", "abc.mp4", 10, age_days=10)
    before = path.stat().st_mtime
    assert cache.cache_path("previews", "abc", ".mp4") == path
    assert path.stat().st_mtime > before + DAY


def test_policy_ask_returns_none_and_others_act(root: Path) -> None:
    put(root, "previews", "a", 100)
    assert cache.apply_policy(cfg.Config(cache_policy="ask")) is None
    assert cache.apply_policy(cfg.Config(cache_policy="keep")).removed == 0  # type: ignore[union-attr]
    assert cache.cache_size() == 100
    prune = cfg.Config(cache_policy="prune", cache_max_gb="1")
    assert cache.apply_policy(prune).removed == 0  # type: ignore[union-attr]
    assert cache.apply_policy(cfg.Config(cache_policy="clear")).removed == 1  # type: ignore[union-attr]


def test_config_defaults_and_validation() -> None:
    config = cfg.load_config()
    assert (config.cache_policy, config.cache_max_gb, config.cache_max_age_days) == (
        "ask",
        "5",
        "0",
    )
    for key, bad in (
        ("cache_policy", "sometimes"),
        ("cache_max_gb", "0"),
        ("cache_max_gb", "lots"),
        ("cache_max_age_days", "-1"),
    ):
        with pytest.raises(cfg.ConfigError):
            cfg.set_value(key, bad)
    assert cfg.set_value("cache_max_gb", "2.50").cache_max_gb == "2.5"
    assert cfg.set_value("cache_max_age_days", "0").cache_max_age_days == "0"


def test_cli_size_prune_clear(root: Path) -> None:
    put(root, "previews", "a", 2048, age_days=5)
    result = runner.invoke(app, ["cache", "size"])
    assert result.exit_code == 0 and "2.0 KB" in result.stdout and "Policy: ask" in result.stdout
    result = runner.invoke(app, ["cache", "prune", "--max-age-days", "1"])
    assert result.exit_code == 0 and "Freed 2.0 KB" in result.stdout
    put(root, "previews", "b", 10)
    assert runner.invoke(app, ["cache", "clear"], input="n\n").exit_code == 1
    assert cache.cache_size() == 10  # declined
    assert runner.invoke(app, ["cache", "clear", "--yes"]).exit_code == 0
    assert cache.cache_size() == 0
