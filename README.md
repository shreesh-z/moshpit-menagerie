# moshpit-menagerie

A local, well-documented datamoshing toolkit: Python, ffmpeg, [ffglitch](https://ffglitch.org)
and an optional PySide6 GUI. 20 modes (classic frame edits, motion-vector edits, motion transfer),
five seeded randomizers, and recipe files that reproduce a render byte for byte. Audio is always
dropped. GPL-3.0-or-later; ffglitch is never bundled.

## Quickstart (60 seconds)

```
uv pip install -e .                  # or: uv pip install 'moshpit-menagerie[gui]'
```

1. **Point it at your ffglitch directory** (download it from ffglitch.org; it is not on PATH):
   `moshpit-menagerie config set ffglitch_dir ~/opt/ffglitch`
2. **Check your setup:** `moshpit-menagerie doctor` (tools, GPU, and a fix hint for every ✗)
3. **Glitch something:** `moshpit-menagerie run bloom in.mp4 -o out.mp4 --seed 1 --region 2:5 -p repeats=40`
4. **See every mode and parameter:** `moshpit-menagerie modes`
5. **Or use the window:** `moshpit-menagerie-gui in.mp4` (needs the `gui` extra and `mpv`)

Requires Python 3.12+, `ffmpeg` and `ffprobe` on PATH. Classic modes work with stock ffmpeg;
vector and transfer modes need ffglitch. An NVIDIA GPU (NVDEC/NVENC/CUDA) or an Intel iGPU
(VAAPI) is used when present, and everything falls back to the CPU.

Each render also writes `out.recipe.toml`; `moshpit-menagerie recipe run out.recipe.toml -o again.mp4`
reproduces it exactly. Audio is always dropped.

## Vector modes (need ffglitch)

`moshpit-menagerie run vortex in.mp4 -o out.mp4 -p strength=6 -p type=rotation` edits the
motion vectors with ffedit. Steps of different kinds can be chained in a recipe; see
`docs/ffglitch-notes.md` for how it works.

## Motion from another clip

```
moshpit-menagerie extract dancer.mp4 -o dancer.npz --overlay dancer_vectors.mp4
moshpit-menagerie run transfer street.mp4 -o out.mp4 -p source=dancer.npz -p weight=0.8
moshpit-menagerie run flow_transfer street.mp4 -o out.mp4 -p source=dancer.mp4   # optical flow
moshpit-menagerie run flow_warp street.mp4 -o out.mp4 -p source=dancer.mp4 -p feedback=0.92
```

See `docs/flow-notes.md` for what runs on the GPU and what falls back to the CPU.

## Let chance decide

```
moshpit-menagerie random dice in.mp4 -o roll.toml --seed 7 --regions
moshpit-menagerie random predator-prey in.mp4 -o cycle.toml --mode bloom
moshpit-menagerie random mutate roll.toml -o child.toml --count 4
moshpit-menagerie recipe run roll.toml -o out.mp4
```

See `docs/randomizers.md`.

## The GUI

```
uv pip install 'moshpit-menagerie[gui]'   # PySide6 + python-mpv; also install mpv
moshpit-menagerie-gui clip.mp4
```

Edit a recipe and watch a 480p preview update; drag on the timeline to limit a step to a time
range; press D for dice and M to mutate. See `docs/gui.md`.

## Documentation

The docs are a mkdocs-material site: concepts (I/P frames, motion vectors, why moshing works),
one page per mode generated from its docstring and declared parameters, a recipes cookbook, GPU
notes, ffglitch notes and troubleshooting.

```
uv pip install -e '.[dev]'
mkdocs serve                      # http://127.0.0.1:8000
python scripts/gallery.py         # optional: render every mode into docs/gallery/ (WebM)
```

The gallery uses a generated test clip unless you pass `--source A.mp4 --partner B.mp4` or put
`a.mp4` and `b.mp4` in `docs/gallery/source/` (git-ignored with the rest of `docs/gallery/`).

## Install on Arch

`packaging/PKGBUILD` is an AUR-style package (set its `url` first). It installs the CLI, the GUI
entry point `moshpit-menagerie-gui`, a desktop entry and an icon. The GPU extras are better taken
from the system on Arch: `python-opencv-cuda` (the pip OpenCV wheel has no CUDA) and
`python-pytorch-cuda`; see `docs/gpu.md`.

## Development

```
ruff format src tests && ruff check . && mypy
python -m pytest -q
```

Tests generate their own media with ffmpeg; those that need ffglitch or a GPU skip cleanly when
it is absent.
