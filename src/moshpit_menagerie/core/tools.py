"""Locate external tools and report their versions.

``ffmpeg`` / ``ffprobe`` are always looked up on PATH.  The ffglitch tools
(``ffgac``, ``ffedit``, ``fflive``) are never expected on PATH; their directory is
resolved in this order (first hit wins, and we remember which source won):

1. the ``--ffglitch-dir`` CLI flag
2. the ``MOSHPIT_MENAGERIE_FFGLITCH_DIR`` environment variable
3. ``ffglitch_dir`` in ``config.toml``
4. PATH, as a last resort
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from moshpit_menagerie.core.config import ENV_PREFIX, load_config
from moshpit_menagerie.core.runner import RunnerError, run

FFMPEG_TOOLS = ("ffmpeg", "ffprobe")
FFGLITCH_TOOLS = ("ffgac", "ffedit", "fflive")
FFGLITCH_ENV = f"{ENV_PREFIX}FFGLITCH_DIR"

SOURCE_FLAG = "--ffglitch-dir flag"
SOURCE_ENV = f"${FFGLITCH_ENV}"
SOURCE_CONFIG = "config.toml"
SOURCE_PATH = "PATH"


@dataclass(frozen=True)
class Tool:
    """A located executable."""

    name: str
    path: Path
    source: str
    version: str


def resolve_ffglitch_dir(flag: str | None = None) -> tuple[Path | None, str]:
    """Return ``(directory, source)`` for the ffglitch tools.

    ``directory`` is ``None`` when nothing was configured, in which case the
    caller should fall back to PATH (source ``PATH``).
    """
    if flag:
        return Path(flag).expanduser(), SOURCE_FLAG
    env = os.environ.get(FFGLITCH_ENV)
    if env:
        return Path(env).expanduser(), SOURCE_ENV
    configured = load_config().ffglitch_dir
    if configured:
        return Path(configured).expanduser(), SOURCE_CONFIG
    return None, SOURCE_PATH


def find_tool(name: str, ffglitch_dir_flag: str | None = None) -> Tool | None:
    """Locate one tool by name; ``None`` if it cannot be found or run."""
    if name in FFGLITCH_TOOLS:
        directory, source = resolve_ffglitch_dir(ffglitch_dir_flag)
        path = _find_in_dir(name, directory) if directory else _which(name)
        if directory is None:
            source = SOURCE_PATH
        elif path is None:
            # A configured dir that lacks the tool is a misconfiguration, but PATH
            # is still the documented last resort, so try it before giving up.
            path, source = _which(name), SOURCE_PATH
    else:
        path, source = _which(name), SOURCE_PATH
    if path is None:
        return None
    return Tool(name, path, source, tool_version(path))


def find_all(ffglitch_dir_flag: str | None = None) -> dict[str, Tool | None]:
    """Locate every tool we know about, keyed by name."""
    names = FFMPEG_TOOLS + FFGLITCH_TOOLS
    return {name: find_tool(name, ffglitch_dir_flag) for name in names}


@lru_cache(maxsize=32)
def tool_version(path: Path) -> str:
    """Return the first line of ``<tool> -version``, or ``"unknown"``."""
    for flag in ("-version", "-h"):
        try:
            result = run([path, flag], check=False)
        except RunnerError:
            return "unknown"
        text = (result.stdout or result.stderr_tail).strip()
        if text:
            return text.splitlines()[0]
    return "unknown"


def require_tool(name: str, ffglitch_dir_flag: str | None = None) -> Tool:
    """Like :func:`find_tool` but raise a helpful error when missing."""
    tool = find_tool(name, ffglitch_dir_flag)
    if tool is None:
        hint = (
            "Install ffmpeg (`sudo pacman -S ffmpeg`)."
            if name in FFMPEG_TOOLS
            else "Download ffglitch from https://ffglitch.org and run "
            "`moshpit-menagerie config set ffglitch_dir /path/to/ffglitch`."
        )
        raise RunnerError(f"Required tool {name!r} was not found. {hint}", [name])
    return tool


def _find_in_dir(name: str, directory: Path) -> Path | None:
    candidate = directory / name
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return None


def _which(name: str) -> Path | None:
    found = shutil.which(name)
    return Path(found) if found else None
