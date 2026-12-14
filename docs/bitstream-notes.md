# Bitstream notes (measured, not assumed)

Findings from `experiments/m4v_split.py` and the Phase 1 tests, on ffglitch 0.10.2 / ffmpeg n9.1.

- **Normalizing with ffgac** (`-g max`) gives exactly one I-frame followed by P-frames and no
  B-frames. The `mpeg4` encoder options `+nopimb+forcemv` and `-fcode` exist only in ffgac, not in
  stock ffmpeg, which is why the fallback path warns that its moshes will be weaker.
- **`melt` therefore needs I-frames to remove.** `normalize(gop=N)` places one every N frames
  (`-g N`); `melt` requests that and then deletes them.
- **Header blocks before later I-frames.** With a GOP, stock ffmpeg writes the full VOS+VOL header
  again, a user-data block (`00 00 01 B2 "Lavc…"`) and a GOV header (`00 00 01 B3` + **3** bytes)
  before each I-VOP. VOP data contains no start codes, so `m4v.py` ends a frame at the first start
  code after its VOP header and gives everything up to the next VOP to the next frame. A first
  version that assumed a 4-byte GOV left these blocks glued to the preceding P-frame (caught by
  `test_header_blocks_travel_with_their_i_frame`).
- **Split/join is byte-identical** on stock-ffmpeg GOP output and on real ffgac output (tests).
- **GPU decode path** (`-hwaccel cuda`, `scale_cuda`, `hwdownload`, piped as `nut` rawvideo into
  ffgac) produces a byte-identical `.m4v` to the CPU path for the same input.
- `scale_cuda` needs `:format=nv12` to cope with 10-bit sources; odd source sizes are scaled to the
  nearest multiple of 16.
- QSV decode/scale is implemented the same way as VAAPI but **untested** (no QSV device available).
