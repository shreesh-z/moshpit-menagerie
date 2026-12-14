"""Experiment: probe ffedit's embedded-Python API and the unit of its motion vectors.

Run:  FFGLITCH_DIR=~/opt/ffglitch python experiments/ffedit_api.py
Makes a clip that pans 4 px right / 2 px down per frame, normalizes it with ffgac, then runs a
probe script inside ffedit that prints what a frame, an entry and ``fcode`` look like.  Findings
are recorded in docs/ffglitch-notes.md (vectors are half-pel: 4 px of pan reads as dx = 8).
"""

from __future__ import annotations

import os
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

PROBE = """
import sys
import numpy as np
seen = [0]
def setup(args):
    print("params:", args["params"], file=sys.stderr)
    return {"features": ["mv"]}
def glitch_frame(frame, stream=None):
    seen[0] += 1
    forward = (frame.get("mv") or {}).get("forward")
    if not forward or seen[0] != 3:
        return
    entry = forward[20][40]
    print("entry type:", type(entry).__name__, "len:", len(entry), file=sys.stderr)
    print("fcode:", frame["mv"]["fcode"], "overflow:", frame["mv"]["overflow"], file=sys.stderr)
    arr = np.array([[(c[0], c[1]) for c in row] for row in forward], dtype=np.int16)
    flat = arr.reshape(-1, 2)
    moving = flat[(flat != 0).any(axis=1)]
    vectors, counts = np.unique(moving, axis=0, return_counts=True)
    print("most common non-zero vector (half-pel):", vectors[counts.argmax()], file=sys.stderr)
"""


def main() -> None:
    ffglitch = Path(os.environ["FFGLITCH_DIR"]).expanduser()
    libdir, name = sysconfig.get_config_var("LIBDIR"), sysconfig.get_config_var("LDLIBRARY")
    env = {**os.environ, "FFGLITCH_LIBPYTHON_PATH": f"{libdir}/{name}"}
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1920x1080",
                        "-frames:v", "1", str(t / "f.png")], check=True)  # fmt: skip
        subprocess.run(["ffmpeg", "-v", "error", "-loop", "1", "-i", str(t / "f.png"), "-vf",
                        "crop=1280:720:x='n*4':y='n*2'", "-t", "2", "-r", "25",
                        "-pix_fmt", "yuv420p", str(t / "pan.mp4")], check=True)  # fmt: skip
        subprocess.run([str(ffglitch / "ffgac"), "-v", "error", "-i", str(t / "pan.mp4"), "-an",
                        "-vcodec", "mpeg4", "-mpv_flags", "+nopimb+forcemv", "-qscale:v", "1",
                        "-fcode", "6", "-g", "max", "-sc_threshold", "max", "-s", "1280x720",
                        "-f", "m4v", str(t / "pan.m4v")], check=True)  # fmt: skip
        (t / "probe.py").write_text(PROBE)
        subprocess.run([str(ffglitch / "ffedit"), "-v", "error", "-i", str(t / "pan.m4v"),
                        "-f", "mv", "-s", str(t / "probe.py"), "-sp", '{"a": 1}',
                        "-o", os.devnull, "-y"], check=True, env=env, stderr=sys.stdout)  # noqa: E501  # fmt: skip


if __name__ == "__main__":
    main()
