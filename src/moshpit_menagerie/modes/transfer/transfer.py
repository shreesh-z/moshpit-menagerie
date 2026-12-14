"""transfer: give the target clip the *motion* of another clip.

What it looks like
    The target's picture is moved by the source's movement: a still street scene sways
    like the dancer in the source, a landscape pans like a handheld camera.  The target's
    own motion can be mixed back in with ``weight``.

Why it happens
    A P-frame is "pixels from the last frame, shifted by these vectors".  We read the
    motion vectors of the source clip (what its MPEG-4 encoder chose), fit them to the
    target's macroblock grid and length, and write ``mv' = (1-w)*mv_target + w*mv_source``
    into the target's stream.  The decoder then drags the target's pixels along the
    source's motion.

Parameters
    source     Video to take the motion from, or a ``.npz`` saved by ``moshpit-menagerie extract``.
    weight     0 keeps the target's motion, 1 replaces it.
    gain       Multiplies the borrowed motion (above 1 exaggerates).
    time_mode  ``stretch`` the source over the target's length, ``loop`` it, or ``pingpong``.
    mask_x0..  Rectangle (fractions of the frame) where the transfer applies.
    regions    Time ranges where it applies.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from moshpit_menagerie.modes.base import ModeParams, ParamError, register
from moshpit_menagerie.modes.transfer.base import (
    TransferContext,
    TransferMode,
    TransferParams,
    transfer_fields,
)
from moshpit_menagerie.mv.extract import load_source_field
from moshpit_menagerie.mv.ffedit_io import apply_field, export_field


@dataclass(frozen=True)
class CodecTransferParams(TransferParams):
    pass


def require_source(params: TransferParams, mode: str) -> Path:
    """The source path, or a readable error when it is unset or missing."""
    if not params.source:
        raise ParamError(f"{mode} needs source=PATH (a video or .npz). Add -p source=PATH.")
    path = Path(params.source).expanduser()
    if not path.is_file():
        raise ParamError(f"{mode}: source {path} does not exist.")
    return path


@register
class Transfer(TransferMode):
    name = "transfer"
    Params = CodecTransferParams

    def apply_stream(
        self, m4v_in: Path, m4v_out: Path, params: ModeParams, ctx: TransferContext
    ) -> None:
        assert isinstance(params, TransferParams)
        source = require_source(params, self.name)
        target = export_field(m4v_in, backend=ctx.backend, job=ctx.job)
        donor = load_source_field(
            source, proxy=ctx.proxy, job=ctx.job, profile=ctx.profile, backend=ctx.backend
        )
        apply_field(m4v_in, m4v_out, transfer_fields(target, donor, params),
                    backend=ctx.backend, job=ctx.job)  # fmt: skip
