# ffglitch notes (ffglitch 0.10.2, linux x86_64)

Everything here was measured on the installed build (`experiments/ffedit_api.py`), because the
official docs for the MPEG-4 features are all marked "TODO". Phase 7 (fflive) is not covered yet.

## Tools and features

- Binaries: `ffgac` (encoder, an ffmpeg fork with `-mpv_flags +nopimb+forcemv` and `-fcode`),
  `ffedit`, `fflive`, plus `qjs`. License GPL; **never bundled** here.
- `ffedit -i clip.m4v` lists the supported features for MPEG-4 Part 2:
  `info`, `mv`, `mv_delta`, `mb`, `gmc`. There is **no qscale / DCT feature** for MPEG-4 in this
  build, so the planned `dct_crush` mode is not implemented.
- `ffedit -i IN -f mv -e out.json` exports, `ffedit -i IN -f mv -a in.json -o OUT.m4v` applies.
- **Script options:** `-s script` and `-sp '<JSON>'` (passed to `setup()` as `args["params"]`).

## Scripting: JavaScript (QuickJS) and Python

- `-s` accepts JavaScript (bundled QuickJS) or Python 3. The docs say Python support is "basic".
- Python needs `libpython` at run time. This build was linked on Ubuntu, but it **does load the
  system `libpython3.14.so`** on Arch when told where it is:
  `FFGLITCH_LIBPYTHON_PATH=/usr/lib/libpython3.14.so`. Without it: "Could not find libpython".
- The embedded interpreter is the *system* Python. It can import `numpy` and our package if
  `PYTHONPATH` points at them (we pass the package root and the running interpreter's
  site-packages).
- **`-sp` cannot carry floats**: ffedit's own parser fails with "floating point numbers are not
  supported". We send `{"payload": "<our JSON as a string>"}` and decode it in `setup()`.
- Python API, as observed:
  - `setup(args)` -> returns `{"features": ["mv"]}`. `args` = `{"features", "input", "output",
    "params"}` (`params` = the `-sp` JSON).
  - `glitch_frame(frame, stream)` is called once per frame (I-frames included), in order.
    **It takes two arguments** (a one-argument function fails with a TypeError).
  - `frame` is a plain `dict`. For an I-frame `frame["mv"]` is empty; for a P-frame it has
    `forward` (list of rows, each a list of per-macroblock entries), `fcode` (`[h, v]`) and
    `overflow` (default `"warn"`; also `"assert"`, `"truncate"`, `"ignore"`).
  - A macroblock entry is an `ArrayOfInts` `[dx, dy]` (supports `len`, indexing and item
    assignment, but **not** iteration or `np.array(...)`), `None` (no vector) or, for 4-MV
    macroblocks, four such entries.
  - Fast read: `np.array([[(c[0], c[1]) for c in row] for row in fw])` (0.4 ms for 720p).
    Fast write: assign `entry[0] = x; entry[1] = y` in place (0.8 ms for 720p, and only changed
    entries need touching).

## Units and ranges

- Vectors are **half-pel**: a clip panning 4 px right and 2 px down per frame exports as
  `(8, 4)` in textured areas (`experiments/ffedit_api.py` prints the dominant vector, `(8, 0)`:
  flat or striped areas only show the component the encoder can observe). Positive x = the macroblock's content comes from the
  right in the reference frame.
- **`fcode` is a one-element list** (`[6]`) in practice, although the docs describe
  `[horizontal, vertical]`; `entries.fcode_pair` accepts both.
- Legal range from `fcode` f: `-(1 << (4 + f))` .. `(1 << (4 + f)) - 1` (f = 6 -> -1024..1023
  half-pel). We clamp to this ourselves and leave `overflow` alone.
- `mv` = vectors as coded; `mv_delta` = difference to the predicted vector. We use `mv`.

## Round trips (tested)

Exporting and re-applying unchanged data reproduces the input **byte for byte**, both through the
JSON path and the script path, and decoded frames are identical.

## Backends in `mv/ffedit_io.py`

1. **script** (preferred): a generated stub script imports `moshpit_menagerie.mv.script_runtime`,
   which runs our vector-mode functions per frame inside ffedit; no giant JSON.
2. **json**: export, edit in numpy in our process, apply. Used when Python scripting is
   unavailable or fails. Both produce identical output for identical steps and seed (tested).
