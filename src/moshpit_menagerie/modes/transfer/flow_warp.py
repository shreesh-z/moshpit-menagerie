"""flow_warp: carry the target's picture along another clip's optical flow, with feedback.

What it looks like
    A fluid, melting smear: the target's pixels are shoved around by the source's movement and
    keep drifting, leaving trails that slowly refresh.  It looks like a datamosh but at full
    resolution, with no blocks and no codec artefacts.

Why it happens
    Each output frame is the previous output displaced along the source's optical flow, with
    a little of the fresh target frame blended back in.  That is the same idea as a P-frame
    ("move last frame's pixels by these vectors") applied to every pixel, and the feedback
    makes the error accumulate just like a mosh.  The result never touches MPEG-4, so it
    needs no ffglitch.

Parameters
    source        Video whose motion drives the warp (looped if shorter than the target).
    strength      Multiplier on the flow (negative runs the motion backwards).
    feedback      How much of the previous output survives each frame
                  (0 = no effect, 0.9 = long trails, 0.99 = almost frozen).
    decay         Fade of the buffer per frame (trails dim as well as drift).
    mix           Blend of the warped buffer with the clean target in the output.
    padding       What to do at the edges: ``border``, ``reflection`` or ``zeros``.
    flow_backend  Optical-flow implementation (see ``flow_transfer``).
    allow_download  Allow fetching RAFT weights (one time).
    regions       Time ranges where the effect is on (outside them the target plays clean).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.modes.base import Choice, Doc, FilePath, ModeParams, Range, register
from moshpit_menagerie.modes.transfer.base import (
    FLOW_BACKENDS,
    TransferContext,
    WarpMode,
)
from moshpit_menagerie.modes.transfer.transfer import require_source
from moshpit_menagerie.render.encode import choose_preset, software_preset
from moshpit_menagerie.render.warp_gpu import PADDING, WarpSettings, render_warp


@dataclass(frozen=True)
class FlowWarpParams(ModeParams):
    source: Annotated[str, FilePath(), Doc("Video whose motion drives the warp.")] = ""
    strength: Annotated[float, Range(-4.0, 4.0), Doc("Multiplier on the optical flow.")] = 1.0
    feedback: Annotated[
        float, Range(0.0, 0.99), Doc("Share of the previous output kept per frame.")
    ] = 0.9
    decay: Annotated[float, Range(0.0, 0.5), Doc("Per-frame fade of the buffer.")] = 0.0
    mix: Annotated[float, Range(0.0, 1.0), Doc("Warped buffer vs clean target in the output.")] = (
        1.0
    )
    padding: Annotated[
        str, Choice(PADDING), Doc("Edge handling when sampling outside the frame.")
    ] = "border"
    flow_backend: Annotated[str, Choice(FLOW_BACKENDS), Doc("Optical-flow implementation.")] = (
        "auto"
    )
    allow_download: Annotated[bool, Doc("Allow downloading RAFT weights (one time).")] = False


def even(value: float) -> int:
    """Nearest even integer, at least 2 (video encoders want even sizes)."""
    return max(2, round(value / 2) * 2)


@register
class FlowWarp(WarpMode):
    name = "flow_warp"
    Params = FlowWarpParams

    def render(
        self,
        target: Path,
        output: Path,
        params: ModeParams,
        ctx: TransferContext,
        codec: str,
        quality: int,
    ) -> str:
        assert isinstance(params, FlowWarpParams)
        source = require_source(params, self.name)  # type: ignore[arg-type]
        t_info, s_info = probe(target), probe(source)
        scale = 480 / t_info.height if ctx.proxy and t_info.height > 480 else 1.0
        size = (even(t_info.width * scale), even(t_info.height * scale))
        settings = WarpSettings(
            params.strength, params.feedback, params.decay, params.mix, params.padding,
            params.regions, params.flow_backend, params.allow_download,
        )  # fmt: skip
        preset = choose_preset(ctx.profile, codec, quality)
        fallback = software_preset(ctx.profile, codec, quality) if preset.is_hardware else None
        used = render_warp(
            target, source, output, settings, size=size, source_size=(s_info.width, s_info.height),
            fps=t_info.fps, preset=preset, fallback=fallback, profile=ctx.profile,
            on_progress=ctx.on_progress, cancel=ctx.cancel,
        )  # fmt: skip
        return used.name
