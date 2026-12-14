# Troubleshooting

Start with `moshpit-menagerie doctor`: every ✗ has a fix hint.

## "ffgac was not found, so ffmpeg's stock mpeg4 encoder is used"

ffglitch is not located. It is searched in this order: `--ffglitch-dir`, the environment
variable `MOSHPIT_MENAGERIE_FFGLITCH_DIR`, `ffglitch_dir` in
`~/.config/moshpit-menagerie/config.toml`, then `PATH`. Fix it once with
`moshpit-menagerie config set ffglitch_dir /path/to/ffglitch` (or in the GUI Settings page).
Classic modes still work with stock ffmpeg, but its P-frames contain intra blocks and fewer motion
vectors, so moshes are weaker. Vector and transfer modes need `ffedit`.

## ffedit cannot run Python scripts

ffglitch's Python scripting needs the system libpython at run time:
`FFGLITCH_LIBPYTHON_PATH=/usr/lib/libpython3.14.so` (the toolkit looks for a libpython itself and sets this
when it finds one). Details in [ffglitch notes](ffglitch-notes.md).

## The GUI shows no video, or crashes at start

- The player embeds mpv by native window id, which needs X11. On Wayland the launcher starts the
  GUI through XWayland (`QT_QPA_PLATFORM=xcb`). If you force `wayland`, video is replaced by a
  message saying so.
- libmpv segfaults after Qt has run unless `LC_NUMERIC` is `C`; the player sets it. If you embed
  the widget in your own program, do the same.
- Install `mpv` (Arch: `sudo pacman -S mpv`) and `python-mpv` (`pip install 'moshpit-menagerie[gui]'`).
- If you close mpv's own window, the player notices and restarts itself on the next action.

## "OpenCV has no CUDA" / the NVOF backend is skipped

The pip wheel `opencv-python` has no CUDA. `auto` quietly uses the next flow backend (torch RAFT,
else CPU Farneback). For the CUDA backends use Arch's `python-opencv-cuda` in a venv with
`--system-site-packages`; see [GPU notes](gpu.md).

## Flow-based modes do almost nothing

Optical flow needs texture. Flat or striped footage (such as ffmpeg's `testsrc2`) gives flow close
to zero. Try real footage with detail and motion.

## A portrait clip looks stretched or sideways

Phone clips are stored landscape with a rotation flag. Current versions read the flag and
normalize them upright. If an old cached copy looks wrong, clear the cache:
`moshpit-menagerie cache clear`.

## Out of disk space

Previews and normalized clips live in `$XDG_CACHE_HOME/moshpit-menagerie`. Use
`moshpit-menagerie cache size`, `cache prune` or `cache clear`, or set a policy in the GUI
Settings page. Renders and recipes are never touched.

## Drag and drop does nothing

Drop files on the media list (left panel). Dropping onto the video itself does not work, because
the video is a separate native window. Use Ctrl+O as a fallback.
