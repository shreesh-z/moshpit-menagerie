from __future__ import annotations

import stat
from pathlib import Path

import pytest

from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core import tools


def _fake_ffgac(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    exe = directory / "ffgac"
    exe.write_text("#!/bin/sh\necho 'ffgac fake 1.0'\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    return exe


def test_resolution_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert tools.resolve_ffglitch_dir() == (None, tools.SOURCE_PATH)
    cfg.set_value("ffglitch_dir", str(tmp_path / "cfg"))
    assert tools.resolve_ffglitch_dir() == (tmp_path / "cfg", tools.SOURCE_CONFIG)
    monkeypatch.setenv(tools.FFGLITCH_ENV, str(tmp_path / "env"))
    assert tools.resolve_ffglitch_dir() == (tmp_path / "env", tools.SOURCE_ENV)
    assert tools.resolve_ffglitch_dir(str(tmp_path / "flag")) == (
        tmp_path / "flag",
        tools.SOURCE_FLAG,
    )


def test_find_ffgac_in_configured_dir(tmp_path: Path) -> None:
    exe = _fake_ffgac(tmp_path / "ff")
    cfg.set_value("ffglitch_dir", str(tmp_path / "ff"))
    tool = tools.find_tool("ffgac")
    assert tool is not None
    assert tool.path == exe and tool.source == tools.SOURCE_CONFIG
    assert tool.version == "ffgac fake 1.0"


def test_flag_beats_config(tmp_path: Path) -> None:
    _fake_ffgac(tmp_path / "flagdir")
    cfg.set_value("ffglitch_dir", str(tmp_path / "empty"))
    tool = tools.find_tool("ffgac", str(tmp_path / "flagdir"))
    assert tool is not None and tool.source == tools.SOURCE_FLAG
