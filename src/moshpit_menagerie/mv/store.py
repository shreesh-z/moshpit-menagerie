"""Save and load ``MotionField`` as ``.npz`` with metadata."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from moshpit_menagerie.mv.field import FieldError, MotionField

STORE_VERSION = 1


def save_field(path: Path, field: MotionField, meta: dict[str, Any] | None = None) -> None:
    """Write ``field`` (compressed) plus ``meta`` (any JSON-serialisable dict)."""
    info = {"version": STORE_VERSION, "units": "half-pel", **(meta or {})}
    np.savez_compressed(
        path,
        vectors=field.vectors,
        valid=field.valid,
        fps=np.float64(field.fps),
        meta=np.array(json.dumps(info)),
    )


def load_field(path: Path) -> tuple[MotionField, dict[str, Any]]:
    """Read a field written by :func:`save_field`; returns ``(field, meta)``."""
    try:
        with np.load(path, allow_pickle=False) as data:
            field = MotionField(data["vectors"], data["valid"], float(data["fps"]))
            meta: dict[str, Any] = json.loads(str(data["meta"]))
    except (OSError, KeyError, ValueError) as exc:
        raise FieldError(
            f"{path} is not a motion field file ({exc}). "
            "Create one with `moshpit-menagerie extract`."
        ) from exc
    return field, meta
