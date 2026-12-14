from __future__ import annotations

import pytest

from moshpit_menagerie.core import config as cfg


def test_missing_file_gives_defaults() -> None:
    assert cfg.load_config() == cfg.Config()


def test_set_get_roundtrip() -> None:
    cfg.set_value("gpu_backend", "cpu")
    cfg.set_value("ffglitch_dir", "/opt/ffglitch")
    assert cfg.get_value("gpu_backend") == "cpu"
    assert cfg.load_config().ffglitch_dir == "/opt/ffglitch"


def test_special_characters_survive() -> None:
    cfg.set_value("gpu_device", 'a "quoted" \\ path')
    assert cfg.get_value("gpu_device") == 'a "quoted" \\ path'


def test_rejects_bad_key_and_value() -> None:
    with pytest.raises(cfg.ConfigError, match="Unknown config key"):
        cfg.set_value("nope", "x")
    with pytest.raises(cfg.ConfigError, match="gpu_backend must be"):
        cfg.set_value("gpu_backend", "amd")


def test_invalid_toml_message() -> None:
    path = cfg.config_path()
    path.parent.mkdir(parents=True)
    path.write_text("this is = = not toml")
    with pytest.raises(cfg.ConfigError, match="not valid TOML"):
        cfg.load_config()
