"""Bundled Lucide icons (ISC licence, ``icons/LICENSE``), tinted to the active theme.

The SVGs draw with ``currentColor``; :func:`icon` swaps that for a palette colour and renders
a pixmap per state (normal, disabled, checked), so icons always match the theme and stay
legible on the accent-coloured checked buttons.  Widgets name their icon with
:func:`set_icon` (stored in the ``iconName`` property) so :func:`refresh_icons` can re-tint
a whole window after a theme switch without each widget knowing about themes.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, Qt
from PySide6.QtGui import QAction, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton

from moshpit_menagerie.gui.theme import Palette, active_palette

ICON_DIR = Path(__file__).parent / "icons"
PROPERTY = "iconName"
SIZE = 20  # logical px; drawn at 2x so it stays crisp on scaled screens


@lru_cache(maxsize=256)
def _pixmap(name: str, colour: str) -> QPixmap:
    """The icon ``name`` drawn in ``colour`` (cached)."""
    svg = (ICON_DIR / f"{name}.svg").read_text(encoding="utf-8").replace("currentColor", colour)
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    image = QImage(SIZE * 2, SIZE * 2, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    pixmap = QPixmap.fromImage(image)
    pixmap.setDevicePixelRatio(2.0)
    return pixmap


def pixmap(name: str, colour: str) -> QPixmap:
    """The icon ``name`` as a pixmap in ``colour`` (for custom painting and empty states)."""
    return _pixmap(name, colour)


def icon(name: str, palette: Palette | None = None) -> QIcon:
    """The icon ``name`` in the colours of ``palette`` (default: the active theme)."""
    pal = palette or active_palette()
    result = QIcon()
    result.addPixmap(_pixmap(name, pal.text), QIcon.Mode.Normal, QIcon.State.Off)
    result.addPixmap(_pixmap(name, pal.accent_text), QIcon.Mode.Normal, QIcon.State.On)
    result.addPixmap(_pixmap(name, pal.text_disabled), QIcon.Mode.Disabled, QIcon.State.Off)
    result.addPixmap(_pixmap(name, pal.text_disabled), QIcon.Mode.Disabled, QIcon.State.On)
    return result


def set_icon(target: QAbstractButton | QAction, name: str) -> None:
    """Give ``target`` the icon ``name`` and remember the name for :func:`refresh_icons`."""
    target.setProperty(PROPERTY, name)
    target.setIcon(icon(name))


def refresh_icons(root: QObject) -> None:
    """Re-tint every icon below ``root`` (call after the theme changed)."""
    for child in [root, *root.findChildren(QObject)]:
        name = child.property(PROPERTY)
        if isinstance(name, str) and isinstance(child, QAbstractButton | QAction):
            child.setIcon(icon(name))
