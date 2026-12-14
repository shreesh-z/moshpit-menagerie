"""``moshpit-menagerie-gui``: starts the GUI, or says what to install if PySide6 is missing."""

from __future__ import annotations

import sys


def main() -> None:
    """Console-script entry point."""
    try:
        from moshpit_menagerie.gui.app import main as run
    except ImportError as exc:
        sys.exit(
            f"The GUI needs PySide6 and python-mpv ({exc}).\n"
            "Install them with:  uv pip install 'moshpit-menagerie[gui]'\n"
            "and make sure mpv is installed (Arch: sudo pacman -S mpv)."
        )
    raise SystemExit(run())
