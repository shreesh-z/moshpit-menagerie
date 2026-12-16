"""flow_transfer: borrow *optical-flow* motion from any video and apply it to the target.

What it looks like
    The target is moved by the motion of another video, measured from what actually moved
    on screen rather than from the vectors an encoder happened to pick. It works with any
    source (phone footage, screen recordings) and leaves no stray vectors in flat areas.
    ``transfer`` (Vector transfer in the GUI) is the same idea using the source's own
    motion vectors.

Why it happens
    Dense optical flow is computed between consecutive source frames, average-pooled to
    16x16 macroblocks and converted to half-pel MPEG-4 vectors (``mv/flow.py``).  From
    there it is the same as ``transfer``.

Backends (``flow_backend``)
    ``auto`` tries NVIDIA Optical Flow, CUDA Farneback, RAFT and finally CPU Farneback,
    using the first one that works.  RAFT needs its small weight file: pass
    ``allow_download=true`` once to fetch it.

Parameters
    Everything from ``transfer``, plus ``flow_backend`` and ``allow_download``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.modes.base import Choice, Doc, ModeParams, register
from moshpit_menagerie.modes.transfer.base import (
    FLOW_BACKENDS,
    TransferContext,
    TransferMode,
    TransferParams,
    transfer_fields,
)
from moshpit_menagerie.modes.transfer.transfer import require_source
from moshpit_menagerie.mv.extract import extract_flow_field
from moshpit_menagerie.mv.ffedit_io import apply_field, export_field


@dataclass(frozen=True)
class FlowTransferParams(TransferParams):
    flow_backend: Annotated[str, Choice(FLOW_BACKENDS), Doc("Optical-flow implementation.")] = (
        "auto"
    )
    allow_download: Annotated[bool, Doc("Allow downloading RAFT weights (one time).")] = False


@register
class FlowTransfer(TransferMode):
    name = "flow_transfer"
    Params = FlowTransferParams

    def apply_stream(
        self, m4v_in: Path, m4v_out: Path, params: ModeParams, ctx: TransferContext
    ) -> None:
        assert isinstance(params, FlowTransferParams)
        source = require_source(params, self.name)
        target = export_field(m4v_in, backend=ctx.backend, job=ctx.job)
        info = probe(m4v_in)  # the flow field is built on the target's macroblock grid
        donor = extract_flow_field(
            source, target_size=(info.width, info.height), flow_backend=params.flow_backend,
            allow_download=params.allow_download, profile=ctx.profile,
            on_progress=ctx.on_progress, cancel=ctx.cancel,
        )  # fmt: skip
        apply_field(m4v_in, m4v_out, transfer_fields(target, donor, params),
                    backend=ctx.backend, job=ctx.job)  # fmt: skip
