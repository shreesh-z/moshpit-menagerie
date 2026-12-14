"""Convert between ffedit's per-macroblock entries and numpy arrays.

ffedit gives ``forward`` as a list of rows; each entry is

* ``[dx, dy]``      one vector (an ``ArrayOfInts`` in scripts, a list in JSON),
* ``None``          no vector (intra macroblock),
* ``[e1, e2, e3, e4]``  four vectors (4-MV macroblock), each ``[dx, dy]`` or ``None``.

Both the script runtime and the JSON backend use these two functions, so they treat
macroblocks identically.  A 4-MV macroblock is represented by the mean of its vectors;
when written back, the change of that mean is added to each of its four vectors.
"""

from __future__ import annotations

from typing import Any

import numpy as np
from numpy.typing import NDArray

from moshpit_menagerie.mv.field import fcode_range

# (row, col) -> (the entry, mean vector it was read as)
FourMv = dict[tuple[int, int], tuple[Any, tuple[int, int]]]


def read_entries(
    forward: Any,
) -> tuple[NDArray[np.int16], NDArray[np.bool_], FourMv]:
    """Read ``forward`` into ``(vectors[rows, cols, 2], valid[rows, cols], four_mv)``."""
    rows = len(forward)
    cols = len(forward[0]) if rows else 0
    vectors = np.zeros((rows, cols, 2), dtype=np.int16)
    valid = np.zeros((rows, cols), dtype=bool)
    four: FourMv = {}
    for r in range(rows):
        row = forward[r]
        for c in range(cols):
            entry = row[c]
            if entry is None:
                continue
            if len(entry) == 4:
                mean = _mean_of_four(entry)
                if mean is None:
                    continue
                four[(r, c)] = (entry, mean)
                vectors[r, c] = mean
            else:
                vectors[r, c, 0] = entry[0]
                vectors[r, c, 1] = entry[1]
            valid[r, c] = True
    return vectors, valid, four


def write_entries(
    forward: Any, old: NDArray[np.int16], new: NDArray[np.int16], four: FourMv
) -> int:
    """Write the entries of ``new`` that differ from ``old`` into ``forward`` (in place).

    Returns the number of macroblocks changed.
    """
    changed = np.argwhere((new != old).any(axis=-1))
    for r, c in changed:
        r, c = int(r), int(c)
        dx, dy = int(new[r, c, 0]), int(new[r, c, 1])
        if (r, c) in four:
            entry, (mean_x, mean_y) = four[(r, c)]
            for sub in entry:
                if sub is not None:
                    sub[0] += dx - mean_x
                    sub[1] += dy - mean_y
        else:
            entry = forward[r][c]
            entry[0] = dx
            entry[1] = dy
    return int(len(changed))


def fcode_pair(fcode: Any) -> tuple[int, int]:
    """``(horizontal, vertical)`` f_code from ffedit's ``fcode`` field.

    The docs promise two numbers but MPEG-4 streams give one (``[6]``), meaning both.
    """
    horizontal = int(fcode[0])
    vertical = int(fcode[1]) if len(fcode) > 1 else horizontal
    return horizontal, vertical


def clamp_to_fcode(vectors: NDArray[np.int16], fcode: Any) -> NDArray[np.int16]:
    """Clip vectors to the legal range of the frame's f_code (a copy)."""
    horizontal, vertical = fcode_pair(fcode)
    lo_x, hi_x = fcode_range(horizontal)
    lo_y, hi_y = fcode_range(vertical)
    out = vectors.copy()
    out[..., 0] = np.clip(out[..., 0], lo_x, hi_x)
    out[..., 1] = np.clip(out[..., 1], lo_y, hi_y)
    return out


def _mean_of_four(entry: Any) -> tuple[int, int] | None:
    subs = [(sub[0], sub[1]) for sub in entry if sub is not None]
    if not subs:
        return None
    return round(sum(s[0] for s in subs) / len(subs)), round(sum(s[1] for s in subs) / len(subs))
