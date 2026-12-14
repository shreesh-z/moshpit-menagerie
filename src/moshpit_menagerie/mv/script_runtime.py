"""Runs INSIDE ffedit's embedded Python: the per-frame glue between ffedit and numpy.

``ffedit -s script.py`` imports a generated stub that does
``from moshpit_menagerie.mv.script_runtime import setup, glitch_frame``.  ffedit then calls
``setup(args)`` once (``args["params"]["payload"]`` is our JSON, as a string) and
``glitch_frame(frame, stream)`` once per frame, in order.  ``params["op"]`` chooses what happens:

``steps``    run vector-mode steps (see ``modes/vector/base.py``) on every P-frame,
``replace``  overwrite the vectors with frame ``t`` of a ``[frames, rows, cols, 2]`` int16 ``.npy``,
``export``   append every frame's vectors to a binary file (see :func:`record_size`).

Keep imports light: this module is loaded by a foreign interpreter on every job.
"""

from __future__ import annotations

import json
import sys
from typing import Any, BinaryIO

import numpy as np

from moshpit_menagerie.modes.vector.base import StepRunner
from moshpit_menagerie.mv.entries import clamp_to_fcode, fcode_pair, read_entries, write_entries

_job: _Job | None = None


def setup(args: dict[str, Any]) -> dict[str, Any]:
    """ffedit entry point: build the job from the ``-sp`` parameters."""
    global _job
    _job = _Job(json.loads(args["params"]["payload"]))
    return {"features": ["mv"]}


def glitch_frame(frame: dict[str, Any], stream: Any = None) -> None:
    """ffedit entry point: process one frame."""
    assert _job is not None, "setup() was not called"
    _job.process(frame)


def record_size(rows: int, cols: int) -> int:
    """Bytes of one *present* export record: vectors (int16 x2) + valid mask (bool)."""
    return rows * cols * 2 * 2 + rows * cols


class _Job:
    def __init__(self, params: dict[str, Any]) -> None:
        self.op: str = params["op"]
        self.t = -1  # frame number; incremented before use
        self.runner: StepRunner | None = None
        self.replacement: Any = None
        self.out: BinaryIO | None = None
        if self.op == "steps":
            self.runner = StepRunner(params["steps"], params["seed"], params["fps"])
        elif self.op == "replace":
            self.replacement = np.load(params["path"], mmap_mode="r")
        elif self.op == "export":
            self.out = open(params["path"], "wb")  # noqa: SIM115 (closed at interpreter exit)
        else:
            raise ValueError(f"unknown op {self.op!r}")

    def process(self, frame: dict[str, Any]) -> None:
        self.t += 1
        mv = frame.get("mv") or {}
        forward = mv.get("forward")
        if not forward:
            if self.out is not None:
                self.out.write(b"\x00")  # no vectors in this frame (I-frame)
            return
        vectors, valid, four = read_entries(forward)
        if self.out is not None:
            self.out.write(b"\x01" + vectors.tobytes() + valid.tobytes())
            self.out.flush()
            return
        new = self._new_vectors(vectors, valid, mv["fcode"])
        if new is not None:
            write_entries(forward, vectors, new, four)

    def _new_vectors(self, vectors: Any, valid: Any, fcode: Any) -> Any:
        if self.runner is not None:
            if not valid.any():
                return None
            return self.runner.process(vectors, valid, self.t, fcode_pair(fcode))
        if self.t >= len(self.replacement):
            print(f"replace: no vectors for frame {self.t}; left unchanged", file=sys.stderr)
            return None
        return clamp_to_fcode(
            np.where(valid[..., None], self.replacement[self.t], vectors).astype(np.int16), fcode
        )
