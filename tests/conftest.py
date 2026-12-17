"""Shared fixtures: isolate config/cache dirs so tests never touch the real ones."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

# GUI tests run without a display and without embedding mpv (set before any QApplication exists).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("MOSHPIT_MENAGERIE_NO_MPV", "1")


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.delenv("MOSHPIT_MENAGERIE_FFGLITCH_DIR", raising=False)
    return tmp_path


@pytest.fixture(autouse=True)
def no_blocking_exit_dialog(monkeypatch: pytest.MonkeyPatch) -> None:
    """Closing a GUI window that did work would open a modal dialog and hang the test."""
    try:
        from moshpit_menagerie.gui.cache_exit import ExitAnswer, ExitPrompts
    except ImportError:  # no PySide6 installed
        return
    monkeypatch.setattr(ExitPrompts, "confirm_exit", lambda *_a: ExitAnswer(clear=None))


@pytest.fixture(autouse=True)
def reset_app_stylesheet() -> Iterator[None]:
    """A theme applied by one GUI test must not restyle the widgets of the next."""
    yield
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:  # no PySide6 installed
        return
    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setStyleSheet("")


# --- shared media + ffglitch fixtures ------------------------------------------------

import shutil  # noqa: E402
import subprocess  # noqa: E402

from moshpit_menagerie.core.tools import FFGLITCH_ENV, find_tool, resolve_ffglitch_dir  # noqa: E402

# Resolved at import time, i.e. BEFORE the autouse fixture isolates the config dir.
_REAL_FFGLITCH_DIR, _ = resolve_ffglitch_dir()


@pytest.fixture
def ffglitch_dir(monkeypatch: pytest.MonkeyPatch) -> str:
    """Point at the user's real ffglitch directory, or skip the test."""
    if _REAL_FFGLITCH_DIR is None:
        pytest.skip("no ffglitch_dir configured (see `moshpit-menagerie doctor`)")
    monkeypatch.setenv(FFGLITCH_ENV, str(_REAL_FFGLITCH_DIR))
    if find_tool("ffgac") is None:
        pytest.skip(f"ffgac not found in {_REAL_FFGLITCH_DIR}")
    return str(_REAL_FFGLITCH_DIR)


def make_clip(
    path: Path, source: str = "testsrc2", seconds: int = 4, size: str = "320x240"
) -> Path:
    """Generate a small H.264 test clip with ffmpeg's lavfi sources (no fixtures in git)."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         f"{source}=size={size}:rate=25", "-t", str(seconds), "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def clip_a(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_clip(tmp_path_factory.mktemp("media") / "a.mp4", "testsrc2")


@pytest.fixture(scope="session")
def clip_b(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return make_clip(tmp_path_factory.mktemp("media") / "b.mp4", "mandelbrot")


@pytest.fixture(scope="session")
def gop_m4v(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An .m4v with an I-frame every 10 frames, made with stock ffmpeg (no ffglitch needed)."""
    media = tmp_path_factory.mktemp("m4v")
    src = make_clip(media / "src.mp4")
    out = media / "gop.m4v"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(src), "-an", "-c:v", "mpeg4", "-bf", "0",
         "-g", "10", "-sc_threshold", "0", "-q:v", "2", "-f", "m4v", str(out)],
        check=True,
    )  # fmt: skip
    return out


@pytest.fixture(scope="session")
def ffgac_m4v(clip_a: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A real ffgac-normalized stream (one I-frame, forced MVs) for ffedit tests."""
    if _REAL_FFGLITCH_DIR is None or not (_REAL_FFGLITCH_DIR / "ffgac").is_file():
        pytest.skip("ffgac not available (see `moshpit-menagerie doctor`)")
    out = tmp_path_factory.mktemp("ffgac") / "norm.m4v"
    subprocess.run(
        [str(_REAL_FFGLITCH_DIR / "ffgac"), "-v", "error", "-i", str(clip_a), "-an",
         "-vcodec", "mpeg4", "-mpv_flags", "+nopimb+forcemv", "-qscale:v", "1", "-fcode", "6",
         "-g", "max", "-sc_threshold", "max", "-s", "320x240", "-f", "m4v", str(out)],
        check=True,
    )  # fmt: skip
    return out


@pytest.fixture(scope="session")
def textured_pan(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """640x368 clip of blurred noise panning 4 px right / 2 px down per frame (flow-friendly)."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    d = tmp_path_factory.mktemp("pan")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
         "color=c=gray:size=1280x720:rate=1,noise=alls=80:allf=t,gblur=sigma=3",
         "-frames:v", "1", str(d / "tex.png")],
        check=True,
    )  # fmt: skip
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(d / "tex.png"), "-vf",
         "crop=640:368:x='n*4':y='n*2'", "-t", "2", "-r", "25", "-pix_fmt", "yuv420p",
         str(d / "pan.mp4")],
        check=True,
    )  # fmt: skip
    return d / "pan.mp4"
