"""Recipes: a complete, re-runnable description of one render, stored as TOML.

A recipe holds the steps (mode + params, regions included), the seed, hashes of
the inputs, output settings and the tool versions used.  Every render writes one
next to its output, and randomizers (Phase 4) return recipes instead of rendering.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomli_w

RECIPE_VERSION = 1


class RecipeError(ValueError):
    """The recipe file is malformed; the message says what to fix."""


@dataclass
class Step:
    """One mode application."""

    mode: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class InputRef:
    """An input clip: ``role`` is ``input`` for the main clip or the param name (``clip_b``)."""

    role: str
    path: str
    sha256: str


@dataclass
class Recipe:
    """Everything needed to reproduce a render."""

    seed: int
    steps: list[Step]
    inputs: list[InputRef] = field(default_factory=list)
    codec: str = "h264"
    quality: int = 20
    tools: dict[str, str] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)  # how it was made (randomizers)

    def main_input(self) -> InputRef:
        """The primary input clip."""
        for ref in self.inputs:
            if ref.role == "input":
                return ref
        raise RecipeError('Recipe has no [[input]] with role = "input". Add one or use --input.')

    def to_toml(self) -> str:
        """Serialise to TOML text."""
        doc: dict[str, Any] = {
            "version": RECIPE_VERSION,
            "seed": self.seed,
            "output": {"codec": self.codec, "quality": self.quality},
            "input": [vars(i) | {} for i in self.inputs],
            "step": [{"mode": s.mode, "params": _clean(s.params)} for s in self.steps],
            "tools": self.tools,
        }
        if self.meta:
            doc["meta"] = _plain(self.meta)
        return tomli_w.dumps(doc)

    def save(self, path: Path) -> None:
        """Write the recipe to ``path``."""
        path.write_text(self.to_toml(), encoding="utf-8")

    @classmethod
    def from_toml(cls, text: str) -> Recipe:
        """Parse TOML text produced by :meth:`to_toml` (or written by hand)."""
        try:
            doc = tomllib.loads(text)
            steps = [Step(s["mode"], dict(s.get("params", {}))) for s in doc["step"]]
            inputs = [
                InputRef(i["role"], i["path"], i.get("sha256", "")) for i in doc.get("input", [])
            ]
            out = doc.get("output", {})
            return cls(
                seed=int(doc["seed"]),
                steps=steps,
                inputs=inputs,
                codec=str(out.get("codec", "h264")),
                quality=int(out.get("quality", 20)),
                tools={str(k): str(v) for k, v in doc.get("tools", {}).items()},
                meta=dict(doc.get("meta", {})),
            )
        except (tomllib.TOMLDecodeError, KeyError, TypeError) as exc:
            raise RecipeError(
                f"Invalid recipe ({type(exc).__name__}: {exc}). "
                "It needs `seed` and at least one [[step]] with a `mode`."
            ) from exc

    @classmethod
    def load(cls, path: Path) -> Recipe:
        """Read a recipe file."""
        return cls.from_toml(path.read_text(encoding="utf-8"))


def _clean(params: dict[str, Any]) -> dict[str, Any]:
    """Drop ``None`` values (TOML has no null) and turn tuples into lists."""
    return {k: _listify(v) for k, v in params.items() if v is not None}


def _listify(value: Any) -> Any:
    if isinstance(value, tuple | list):
        return [_listify(v) for v in value]
    return value


def _plain(value: Any) -> Any:
    """Make nested data TOML-safe: numpy scalars become Python numbers, tuples become lists."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items() if v is not None}
    if isinstance(value, tuple | list):
        return [_plain(v) for v in value]
    if hasattr(value, "item"):  # numpy scalar
        return _plain(value.item())
    return value
