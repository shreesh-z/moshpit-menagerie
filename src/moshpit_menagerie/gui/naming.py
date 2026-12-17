"""Human-readable names and one-line summaries for modes and steps.

Recipes and the CLI keep the real snake_case names (``hold_and_bleed``); everything the user
reads in the GUI goes through :func:`display_name` so the wording is the same in the chooser,
the step list, the parameter header, the mutate cards and messages.
"""

from __future__ import annotations

import re
import sys
import textwrap
from typing import Any

from moshpit_menagerie.core.gallery import CATEGORY_ORDER
from moshpit_menagerie.modes.base import Mode, param_specs

# Names that say more than the snake_case key does (recipes and the CLI keep the real keys).
DISPLAY_NAMES = {
    "transfer": "Vector transfer",
    "flow_transfer": "Optical flow transfer",
}
# Modes listed in this order inside their group (the rest keep registry order after them).
LIST_ORDER = ("transfer", "flow_transfer", "flow_warp")


def list_position(mode_name: str) -> int:
    """Sort key for the chooser: modes in :data:`LIST_ORDER` first, in that order."""
    return LIST_ORDER.index(mode_name) if mode_name in LIST_ORDER else len(LIST_ORDER)


def tutorial_order(modes: list[Mode]) -> list[Mode]:
    """``modes`` grouped classic, vector, transfer, each group in chooser order."""
    return sorted(modes, key=lambda m: (CATEGORY_ORDER.index(m.category), list_position(m.name)))


def display_name(mode_name: str) -> str:
    """``hold_and_bleed`` -> ``Hold and bleed``; ``transfer`` -> ``Vector transfer``."""
    if mode_name in DISPLAY_NAMES:
        return DISPLAY_NAMES[mode_name]
    text = mode_name.replace("_", " ")
    return text[:1].upper() + text[1:]


def _section(doc: str, title: str) -> str:
    """The dedented body of the docstring section called ``title`` ('' if absent)."""
    lines = doc.strip().splitlines()[1:]
    body: list[str] = []
    inside = False
    for line in lines:
        if line and not line.startswith((" ", "\t")):
            inside = line.strip().lower() == title.lower()
            continue
        if inside:
            body.append(line)
    return textwrap.dedent("\n".join(body)).strip()


def looks_like(mode: Mode) -> str:
    """The first sentence of the mode docstring's "What it looks like" section.

    Falls back to the docstring's summary line, so a mode without the section still reads.
    """
    doc = (sys.modules[type(mode).__module__].__doc__ or mode.name).strip()
    text = " ".join(_section(doc, "What it looks like").split())
    if not text:
        text = doc.splitlines()[0].split(":", 1)[-1].strip()
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return first if first.endswith((".", "!", "?")) else first + "."


def short_value(value: Any) -> str:
    """A parameter value as short text: floats to 3 significant digits, files by name."""
    if isinstance(value, float):
        return f"{value:.3g}"
    if isinstance(value, str) and ("/" in value or "\\" in value):
        return value.replace("\\", "/").rsplit("/", 1)[-1]  # a file: show its name
    return str(value)


def changed_params(mode: Mode, params: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    """``(name, value, default)`` for every non-default parameter except ``regions``."""
    out = []
    for spec in param_specs(mode.Params):
        if spec.name == "regions" or spec.name not in params:
            continue
        value = params[spec.name]
        if value != spec.default and not (spec.default in ("", None) and value in ("", None)):
            out.append((spec.name, value, spec.default))
    return out


def step_summary(mode: Mode, params: dict[str, Any]) -> str:
    """``repeats 12 · spacing 3`` (the non-default parameters), or 'defaults'."""
    changed = changed_params(mode, params)
    if not changed:
        return "default settings"
    return " · ".join(
        f"{name.replace('_', ' ')} {short_value(value)}" for name, value, _d in changed
    )


def region_count(params: dict[str, Any]) -> int:
    """How many regions a step is limited to (0 = the whole clip)."""
    return len(params.get("regions") or [])
