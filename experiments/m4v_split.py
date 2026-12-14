"""Experiment: what does real ffgac / ffmpeg MPEG-4 output look like at the byte level?

Run:  python experiments/m4v_split.py FFGAC_OR_FFMPEG [GOP]
Prints the VOP types and the start codes found between VOPs.  Findings are recorded in
docs/bitstream-notes.md.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path


def main(encoder: str, gop: str = "max") -> None:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.m4v"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25",
             "-t", "2", "-an", "-vcodec", "mpeg4", "-qscale:v", "1", "-g", gop, "-bf", "0",
             "-sc_threshold", "0", "-f", "m4v", str(out)] if "ffmpeg" in encoder else
            [encoder, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25",
             "-t", "2", "-an", "-vcodec", "mpeg4", "-mpv_flags", "+nopimb+forcemv",
             "-qscale:v", "1", "-fcode", "6", "-g", gop, "-sc_threshold", "max",
             "-f", "m4v", str(out)],
            check=True,
        )  # fmt: skip
        data = out.read_bytes()
    vops = [m.start() for m in re.finditer(b"\x00\x00\x01\xb6", data)]
    print("VOPs:", "".join("IPBS"[data[i + 4] >> 6] for i in vops))
    for m in re.finditer(b"\x00\x00\x01([\xb0-\xb5])", data):
        print(f"start code B{m.group(1)[0] & 15:X} at byte {m.start()}")


if __name__ == "__main__":
    main(*sys.argv[1:])
