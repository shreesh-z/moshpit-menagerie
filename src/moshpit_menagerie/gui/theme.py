"""Themes (``theme.qss`` loud default, ``theme_calm.qss``) and the user's GUI preferences.

Preferences live in ``config.toml`` next to everything else (``theme``, ``reduce_motion``),
so the CLI's ``config get/set`` and the settings page edit the same values.  Widgets that
animate or autoplay ask :class:`Prefs` whether motion is reduced and listen for changes, so
the setting takes effect immediately.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from moshpit_menagerie.core import config as cfg

THEME_FILES = {"loud": "theme.qss", "calm": "theme_calm.qss"}
THEME_DIR = Path(__file__).parent


def stylesheet(name: str) -> str:
    """The QSS text of a theme (unknown names fall back to ``loud``)."""
    return (THEME_DIR / THEME_FILES.get(name, THEME_FILES["loud"])).read_text(encoding="utf-8")


class Prefs(QObject):
    """Theme and reduce-motion setting, backed by ``config.toml``."""

    themeChanged = Signal(str)
    reduceMotionChanged = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        config = cfg.load_config()
        self._theme = config.theme if config.theme in THEME_FILES else "loud"
        self._reduce = config.reduce_motion == "true"

    @property
    def theme(self) -> str:
        return self._theme

    @property
    def reduce_motion(self) -> bool:
        return self._reduce

    def set_theme(self, name: str, *, save: bool = True) -> None:
        """Switch theme at runtime and (optionally) remember it."""
        if name not in THEME_FILES:
            raise cfg.ConfigError(f"Unknown theme {name!r}; choose from: {', '.join(THEME_FILES)}.")
        self._theme = name
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(stylesheet(name))
        if save:
            cfg.set_value("theme", name)
        self.themeChanged.emit(name)

    def set_reduce_motion(self, value: bool, *, save: bool = True) -> None:
        """Turn UI animation off (or on) everywhere."""
        self._reduce = value
        if save:
            cfg.set_value("reduce_motion", "true" if value else "false")
        self.reduceMotionChanged.emit(value)
