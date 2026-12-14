"""Mode plumbing: typed parameters, the ``Mode`` ABC and a tiny registry.

Parameters
----------
A mode's parameters are a frozen dataclass derived from :class:`ModeParams`.  Each
field is annotated ``Annotated[T, Range(lo, hi), Doc("...")]`` (``Choice`` and
``FilePath`` are also available).  That single declaration feeds the CLI
(``--param k=v`` parsing and validation), the randomizers (sampling inside the
Range) and the GUI (sliders and tooltips).  Params stay flat so every one has the
address ``/moshpit-menagerie/<mode>/<param>`` for live mode later.

Regions
-------
``regions`` is a list of ``(start_s, end_s)`` pairs common to every mode; empty
means the whole clip.  :meth:`FrameMode.apply` cuts the frame list into those segments
and calls :meth:`FrameMode.transform` on each, so a classic mode only has to handle one
segment.
"""

from __future__ import annotations

import types
import typing
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import MISSING, dataclass, fields
from pathlib import Path
from typing import Annotated, Any, ClassVar, get_args, get_origin

import numpy as np

from moshpit_menagerie.bitstream.m4v import Frame

Region = tuple[float, float]


class ParamError(ValueError):
    """A parameter is unknown, malformed or out of range; the message says how to fix it."""


@dataclass(frozen=True)
class Range:
    """Inclusive numeric bounds (also the slider range and the sampling range)."""

    lo: float
    hi: float


@dataclass(frozen=True)
class Doc:
    """Human-readable description (CLI help, GUI tooltip, generated docs)."""

    text: str


@dataclass(frozen=True)
class Choice:
    """The value must be one of ``options``."""

    options: tuple[str, ...]


@dataclass(frozen=True)
class FilePath:
    """The value is a path to a media file (the GUI shows a file picker)."""


@dataclass(frozen=True)
class ModeParams:
    """Base class for all parameter sets.  Subclass and add flat, annotated fields."""

    regions: Annotated[
        tuple[Region, ...],
        Doc("Time ranges (start_s, end_s) the mode affects; empty means the whole clip."),
    ] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ModeParams:
        """Build and validate params from plain values (CLI, TOML, randomizers)."""
        specs = {s.name: s for s in param_specs(cls)}
        unknown = set(data) - set(specs)
        if unknown:
            raise ParamError(
                f"Unknown parameter(s) {sorted(unknown)}. Valid: {', '.join(sorted(specs))}."
            )
        values = {name: specs[name].coerce(value) for name, value in data.items()}
        return cls(**values)

    def to_dict(self) -> dict[str, Any]:
        """Plain values suitable for TOML (regions become lists)."""
        out: dict[str, Any] = {}
        for f in fields(self):
            value = getattr(self, f.name)
            out[f.name] = [list(r) for r in value] if f.name == "regions" else value
        return out


@dataclass(frozen=True)
class ParamSpec:
    """Introspected description of one parameter."""

    name: str
    type: type
    default: Any
    range: Range | None
    doc: str
    choices: tuple[str, ...] | None
    is_file: bool

    def coerce(self, value: Any) -> Any:
        """Convert ``value`` (possibly a CLI string) to this parameter's type and validate it."""
        if self.name == "regions":
            return _coerce_regions(value)
        try:
            converted = _convert(self.type, value)
        except (TypeError, ValueError) as exc:
            raise ParamError(
                f"Parameter {self.name!r} expects {self.type.__name__}, got {value!r}."
            ) from exc
        if self.range and not (self.range.lo <= converted <= self.range.hi):
            raise ParamError(
                f"Parameter {self.name!r} must be between {self.range.lo} and "
                f"{self.range.hi} (got {converted})."
            )
        if self.choices and converted not in self.choices:
            raise ParamError(f"Parameter {self.name!r} must be one of {', '.join(self.choices)}.")
        return converted


def param_specs(params_cls: type[ModeParams]) -> list[ParamSpec]:
    """Describe every field of ``params_cls`` (name, type, default, range, doc)."""
    hints = typing.get_type_hints(params_cls, include_extras=True)
    specs = []
    for f in fields(params_cls):
        hint = hints[f.name]
        base, meta = (
            (get_args(hint)[0], get_args(hint)[1:]) if get_origin(hint) is Annotated else (hint, ())
        )
        default = f.default if f.default is not MISSING else None
        specs.append(
            ParamSpec(
                name=f.name,
                type=_plain_type(base),
                default=default,
                range=next((m for m in meta if isinstance(m, Range)), None),
                doc=next((m.text for m in meta if isinstance(m, Doc)), ""),
                choices=next((m.options for m in meta if isinstance(m, Choice)), None),
                is_file=any(isinstance(m, FilePath) for m in meta),
            )
        )
    return specs


def _plain_type(hint: Any) -> type:
    """Reduce ``int | None`` etc. to a concrete class; non-class hints become ``object``."""
    if get_origin(hint) in (typing.Union, types.UnionType):
        args = [a for a in get_args(hint) if a is not type(None)]
        return _plain_type(args[0])
    return hint if isinstance(hint, type) else object


def _convert(target: type, value: Any) -> Any:
    if target is bool:
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered not in ("true", "false", "1", "0", "yes", "no"):
                raise ValueError(value)
            return lowered in ("true", "1", "yes")
        return bool(value)
    if target is int:
        number = float(value)
        if number != int(number):
            raise ValueError(value)
        return int(number)
    if target in (float, str):
        return target(value)
    return value


def _coerce_regions(value: Any) -> tuple[Region, ...]:
    """Accept ``[(a, b), ...]`` or ``["a:b", ...]``; validate ``a < b``."""
    regions: list[Region] = []
    for item in value:
        if isinstance(item, str):
            start_text, sep, end_text = item.partition(":")
            if not sep:
                raise ParamError(f"Region {item!r} must look like START:END in seconds.")
            item = (start_text, end_text)
        start, end = float(item[0]), float(item[1])
        if not 0 <= start < end:
            raise ParamError(f"Region {start}:{end} must satisfy 0 <= start < end.")
        regions.append((start, end))
    return tuple(regions)


@dataclass
class ModeContext:
    """Everything a mode may need besides the frames: randomness, timing, extra clips."""

    rng: np.random.Generator
    fps: float
    load_clip: Callable[[str], list[Frame]]  # second clip, normalized to the same size


def region_slices(n_frames: int, fps: float, regions: tuple[Region, ...]) -> list[slice]:
    """Convert second-based regions to non-overlapping frame slices (whole clip if empty)."""
    if not regions:
        return [slice(0, n_frames)]
    slices: list[slice] = []
    for start, end in sorted(regions):
        lo, hi = int(start * fps), min(n_frames, int(np.ceil(end * fps)))
        if slices and lo < slices[-1].stop:
            lo = slices[-1].stop  # clip overlap with the previous region
        if lo < hi:
            slices.append(slice(lo, hi))
    return slices


class Mode(ABC):
    """Root of all modes.  Subclasses set the class attributes below."""

    name: ClassVar[str]
    category: ClassVar[str]
    Params: ClassVar[type[ModeParams]]

    def gop(self, params: ModeParams) -> int | None:
        """I-frame interval the input must be normalized with (``None`` = one I-frame)."""
        return None


class FrameMode(Mode):
    """A bitstream-level mode: pure function on the list of frames (classic modes)."""

    def apply(self, frames: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        """Run :meth:`transform` on each region and stitch the result back together."""
        out: list[Frame] = []
        cursor = 0
        for seg in region_slices(len(frames), ctx.fps, params.regions):
            out += frames[cursor : seg.start]  # untouched gap before the region
            out += self.transform(frames[seg], params, ctx)
            cursor = seg.stop
        return out + frames[cursor:]

    @abstractmethod
    def transform(self, segment: list[Frame], params: ModeParams, ctx: ModeContext) -> list[Frame]:
        """Glitch one contiguous segment of frames and return the new segment."""


_REGISTRY: dict[str, Mode] = {}


def register[M: type[Mode]](cls: M) -> M:
    """Class decorator: add a mode to the registry under ``cls.name``."""
    if cls.name in _REGISTRY:
        raise ValueError(f"Mode {cls.name!r} is already registered.")
    _REGISTRY[cls.name] = cls()
    return cls


def get_mode(name: str) -> Mode:
    """Look up a mode by name."""
    import_all_modes()
    try:
        return _REGISTRY[name]
    except KeyError:
        raise ParamError(
            f"Unknown mode {name!r}. Available: {', '.join(sorted(_REGISTRY))}. "
            "Run `moshpit-menagerie modes` for details."
        ) from None


def all_modes() -> list[Mode]:
    """Every registered mode, sorted by category then name."""
    import_all_modes()
    return sorted(_REGISTRY.values(), key=lambda m: (m.category, m.name))


def import_all_modes() -> None:
    """Import the mode packages so their ``@register`` decorators run."""
    import moshpit_menagerie.modes.classic  # noqa: F401
    import moshpit_menagerie.modes.transfer  # noqa: F401
    import moshpit_menagerie.modes.vector  # noqa: F401


def resolve_path(value: str) -> Path:
    """Expand ``~`` in a user-supplied clip path."""
    return Path(value).expanduser()
