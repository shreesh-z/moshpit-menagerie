"""Design tokens and the QSS theme engine, plus the user's GUI preferences.

Each theme is a :class:`Palette` (colour roles and a few size knobs).  One template,
``theme.qss.tmpl``, turns a palette into a stylesheet, so themes can never drift apart and
every colour has a role name instead of a hex value scattered over files.  Widgets that paint
themselves (timeline, splitter handles, video placeholder) read the same palette through
:func:`active_palette`.  To add a theme: define a ``Palette``, register it in ``PALETTES`` and
add its name to ``core.config.THEMES``; the View menu and Settings list it automatically.

Roles, in short: ``bg``/``surface``/``surface_raised`` are three depths of background;
``accent`` marks the one primary action and the selection, ``accent_alt`` the headings,
``danger``/``ok``/``warn`` carry state (always with a word or shape as well: colour is never
the only signal), ``focus`` is the keyboard ring.

Preferences live in ``config.toml`` next to everything else (``theme``, ``reduce_motion``),
so the CLI's ``config get/set`` and the settings page edit the same values.  Widgets that
animate or autoplay ask :class:`Prefs` whether motion is reduced and listen for changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from string import Template

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from moshpit_menagerie.core import config as cfg

THEME_DIR = Path(__file__).parent
TEMPLATE = "theme.qss.tmpl"

# Spacing scale (px): use these in layouts instead of ad-hoc numbers.
SPACE_XS, SPACE_S, SPACE_M, SPACE_L, SPACE_XL = 4, 8, 12, 16, 24


@dataclass(frozen=True)
class Palette:
    """Colour roles and size knobs of one theme."""

    name: str
    bg: str
    surface: str
    surface_raised: str
    hover: str
    border: str
    border_strong: str
    text: str
    text_muted: str
    text_disabled: str
    accent: str
    accent_text: str
    accent_alt: str
    danger: str
    ok: str
    warn: str
    focus: str
    deep: str  # behind painted widgets (timeline, video placeholder)
    frame_i: str
    frame_p: str
    frame_b: str
    frame_s: str
    region: str
    playhead: str
    base_pt: float  # body text size
    radius: int  # controls
    radius_lg: int  # cards and panels

    def tokens(self) -> dict[str, str]:
        """Every ``$name`` the template may use."""
        out = {k: str(v) for k, v in self.__dict__.items()}
        out["body_pt"] = f"{self.base_pt:g}"
        out["title_pt"] = f"{self.base_pt + 5:g}"
        out["small_pt"] = f"{self.base_pt - 1.5:g}"
        return out


CALM = Palette(
    name="calm",
    bg="#1f252b",
    surface="#262d34",
    surface_raised="#2d353d",
    hover="#38444e",
    border="#3a4650",
    border_strong="#52606c",
    text="#dde4ea",
    text_muted="#93a1ad",
    text_disabled="#6d7a85",
    accent="#4f8f8b",
    accent_text="#10181c",
    accent_alt="#8cc3bd",
    danger="#d98a82",
    ok="#8cc3a0",
    warn="#e6c07b",
    focus="#e6c07b",
    deep="#161b20",
    frame_i="#f2c14e",
    frame_p="#3fb4cf",
    frame_b="#d98ab8",
    frame_s="#7d8a95",
    region="#ff2d95",
    playhead="#ffffff",
    base_pt=10,
    radius=6,
    radius_lg=8,
)

PALETTES = {"calm": CALM}  # add a Palette here (and its name to core.config.THEMES)

_active = CALM


def active_palette() -> Palette:
    """The palette of the theme currently applied (what painted widgets draw with)."""
    return _active


def palette_for(name: str) -> Palette:
    """The palette called ``name`` (unknown names fall back to ``calm``)."""
    return PALETTES.get(name, CALM)


def stylesheet(name: str) -> str:
    """The QSS text of a theme (unknown names fall back to ``calm``)."""
    text = (THEME_DIR / TEMPLATE).read_text(encoding="utf-8")
    return Template(text).substitute(palette_for(name).tokens())


def app_font(palette: Palette) -> QFont:
    """The system's default font at the theme's body size (no family is forced)."""
    font = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
    font.setPointSizeF(palette.base_pt)
    return font


class Prefs(QObject):
    """Theme and reduce-motion setting, backed by ``config.toml``."""

    themeChanged = Signal(str)
    reduceMotionChanged = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        global _active
        config = cfg.load_config()
        self._theme = config.theme if config.theme in PALETTES else "calm"
        self._reduce = config.reduce_motion == "true"
        _active = palette_for(self._theme)

    @property
    def theme(self) -> str:
        return self._theme

    @property
    def palette(self) -> Palette:
        return palette_for(self._theme)

    @property
    def reduce_motion(self) -> bool:
        return self._reduce

    def set_theme(self, name: str, *, save: bool = True) -> None:
        """Switch theme at runtime and (optionally) remember it."""
        global _active
        if name not in PALETTES:
            raise cfg.ConfigError(f"Unknown theme {name!r}; choose from: {', '.join(PALETTES)}.")
        self._theme = name
        _active = palette_for(name)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setFont(app_font(_active))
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
