"""Window sizing that respects the screen it opens on.

The window used to open at a fixed 1500x900 logical pixels.  On a 1080p screen with a panel,
or at 1.25x/1.5x display scaling (a logical desktop of only 1536x960 / 1280x800), that is
larger than the screen: the window manager then squeezes the layout below its minimum and
widgets overlap.  :func:`initial_size` picks a size that always fits.
"""

from __future__ import annotations

PREFERRED = (1500, 900)
MIN_SIZE = (1000, 560)
SCREEN_FRACTION = 0.9  # leave room for panels, title bars and docks


def initial_size(available: tuple[int, int]) -> tuple[int, int]:
    """Size for a new window on a screen whose usable area is ``available`` (logical px).

    Parameters
    ----------
    available : tuple[int, int]
        Width and height of the screen's available geometry, in logical pixels.

    Returns
    -------
    tuple[int, int]
        The preferred size, shrunk to ``SCREEN_FRACTION`` of the screen where needed, but never
        below ``MIN_SIZE`` (on a screen smaller than that the layout scrolls instead).
    """
    width = min(PREFERRED[0], int(available[0] * SCREEN_FRACTION))
    height = min(PREFERRED[1], int(available[1] * SCREEN_FRACTION))
    return max(width, MIN_SIZE[0]), max(height, MIN_SIZE[1])


def splitter_sizes(total: int) -> list[int]:
    """Split ``total`` px between media bin, player and recipe panel (about 17/50/33 %)."""
    left, right = int(total * 0.17), int(total * 0.33)
    return [left, total - left - right, right]
