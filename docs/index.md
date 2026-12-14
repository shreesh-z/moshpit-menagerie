# moshpit-menagerie

A local, well-documented datamoshing toolkit: Python, ffmpeg, [ffglitch](https://ffglitch.org)
and an optional PySide6 GUI. It breaks the way video compression works, on purpose, and gives you
the knobs: 20 modes, seeded randomizers, and a recipe file that reproduces any result byte for
byte.

## 60-second quickstart

1. **Point it at your ffglitch directory** (ffglitch is never bundled; get it from
   [ffglitch.org](https://ffglitch.org)):
   `moshpit-menagerie config set ffglitch_dir ~/opt/ffglitch`
2. **Check your setup:** `moshpit-menagerie doctor` (tools, GPU, what to install for each ✗).
3. **Glitch something:**
   `moshpit-menagerie run bloom in.mp4 -o out.mp4 --seed 1 --region 2:5 -p repeats=40`
4. **See every mode:** `moshpit-menagerie modes`, or the [Modes](modes/index.md) pages.
5. **Prefer a window?** `moshpit-menagerie-gui clip.mp4` ([GUI guide](gui.md)).

Every render also writes `out.recipe.toml`; `moshpit-menagerie recipe run out.recipe.toml -o again.mp4`
reproduces it exactly. Audio is always dropped.

## Where to go next

- [Concepts](concepts.md): I-frames, P-frames, motion vectors, macroblocks, and why moshing works.
- [Modes](modes/index.md): what each one looks like, the codec mechanism behind it, its parameters.
- [Recipes cookbook](cookbook.md): copy-paste combinations.
- [GPU notes](gpu.md) and [Troubleshooting](troubleshooting.md).

Licensed GPL-3.0-or-later.
