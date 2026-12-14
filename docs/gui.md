# The GUI

`moshpit-menagerie-gui [VIDEO ...]` (needs the `gui` extra: PySide6 and python-mpv, plus a system
`mpv`). Everything the GUI does is a call into the same core library as the CLI.

## Layout

| Area | What it does |
|---|---|
| **Media** (left) | Drop videos in, or Ctrl+O. Each clip has a thumbnail and two badges: `proxy ✓/✗` and `full ✓/✗` say whether its glitch-ready MPEG-4 version is already cached. Double-click loads a clip; items can be dragged onto a "source" or "clip_b" field. |
| **Player** (centre) | mpv embedded in the window. **A** = the original proxy, **B** = the moshed preview; `B` flips between them at the same position. Frame-step with ← / →. **Show partner clip** (`P`) switches the viewer to the second clip a mode borrows from (see below). Portrait phone clips (stored landscape with a rotation flag) open upright and portrait. |
| **Timeline** (under the player) | One tick per frame of the video being shown: tall yellow = I-frame, cyan = P-frame. Drag to make a region, drag a region's edge to resize it, right-click to delete, click to seek. Regions belong to the selected step. |
| **Recipe** (right) | Mode picker (Classic / Vector / Transfer / Random), the step list, and a parameter form generated from the mode's declared ranges. Hover a mode for its docstring (what it looks like, why it happens, parameters). |
| **Jobs** (bottom) | Every slow task with progress, Cancel and "Open folder". The pool is `min(cores // 2, 4)` wide (at least 2). |
| **Status line** | Always visible. Problems appear here (red) and in the job row, never in a modal dialog. |

## Preview first

Every edit (a slider, a region, a new step, the seed) restarts a 300 ms timer. When it fires the
recipe is rendered on the 480p proxy in a job and shown as **B**. A newer edit cancels an older
preview still running, and previews are cached, so undoing an edit is instant. **Render full**
(`R`) is always explicit: it renders the original resolution next to the clip in `moshpit-out/`,
with its `.recipe.toml`, and never overwrites an earlier render.

## Partner clips

Some modes (`cross_mosh`, `splice_swap`, `transfer`, `flow_transfer`, `flow_warp`) need a second
clip. The **Partner clip** drop-down fills those empty parameters when you add the step (or pick
a partner while the step is selected); the step's own `clip_b` / `source` field always wins. The
partner's 480p proxy is prepared in a background job, and **Show partner clip** (`P`) in the
viewer switches to it at the same position; the button then reads *Show main clip*. The A/B
button (`B`) returns to the main clip, and a newly finished preview leaves the partner view. The
timeline shows the partner's frame structure while it is on screen.

## Randomizers and Mutate

- **D** (or Random > Chaos dice) rolls a recipe. Each roll uses a fresh seed that shows in the Seed
  box, so a roll you like can be reproduced. Markov, logistic and predator-prey use the same
  buttons; a *partner clip* (drop-down) enables the modes that need a second clip.
- Without ffglitch the randomizers only offer classic modes, and say so in the status line.
- **M** opens the Mutate view: four mutants of the current recipe, previewed side by side. *Adopt*
  (or press 1-4) makes one the current recipe and the parent of four new mutants; *Mutate again*
  re-rolls from the same parent. (The mpv windows swallow mouse clicks, so adopting is a button or
  a key, not a click on the video.)

## Recipes and the CLI

*Save recipe* writes a full recipe (with full input hashes); *Open recipe* loads one, including its
clip. **Copy as CLI command** puts the equivalent `moshpit-menagerie run ...` on the clipboard
(parameters at their defaults are left out); with several steps it saves the recipe file and
copies `recipe run`. A test renders with the GUI and with the copied command and compares decoded
frames.

## Keyboard

| Key | Action | Key | Action |
|---|---|---|---|
| Space | play / pause | R | render full |
| ← / → | step one frame | D | roll the dice |
| B | toggle A / B | M | mutate |
| Ctrl+O | open video | Ctrl+S | save recipe |
| Ctrl+Shift+O | open recipe | Ctrl+, | settings |

Plain-letter shortcuts do not fire while you are typing in a field.

## Accessibility

Controls are at least 36-48 px tall, keyboard focus is drawn with a thick ring, I-frames are
taller as well as differently coloured, regions can also be typed (`1.5:3, 6:8`), nothing blocks
the window while work runs, and **Reduce motion** (View menu or Settings) turns the busy bars into
plain text and stops mutant previews from autoplaying. Two themes: **loud** (default) and **calm**,
switchable at runtime; both are plain QSS files (`gui/theme.qss`, `gui/theme_calm.qss`).

## Settings

A normal window (not a dialog). ffglitch folder with live ✓/✗ for `ffgac`, `ffedit` and `fflive`
(using the same lookup the CLI uses), GPU backend and device, cache folder with a two-click
*Clear cache*, theme and reduce motion. It writes the same `config.toml` as
`moshpit-menagerie config set`.

## Cache cleanup

Previews, normalized clips and thumbnails pile up under the cache folder. What happens to them
when you close the window is a standing policy (`cache_policy`):

| Policy | On exit |
|---|---|
| `ask` (default) | The exit dialog shows the cache size: **Quit and clear cache** or **Quit and keep cache**. Skipped when the cache is under 1 MiB. |
| `clear` | The cache is emptied. |
| `prune` | Auto-trim: entries unused longest are deleted until the cache is under `cache_max_gb` (default 5) and, if set, nothing is older than `cache_max_age_days`. Also runs when the program starts. |
| `keep` | Nothing is deleted. |

The dialog's **Remember my cache choice** box saves your answer as a policy: clear becomes
`clear`, keep becomes `prune` (kept, but trimmed to the limit, so it cannot grow forever).
**Settings → Cache → Show the exit prompt again** switches back to `ask`.

The same dialog is the "are you sure you want to quit?" check. It appears whenever jobs are still
running (quitting cancels them) or you have done work this session (previews, renders, saved
files, recipe steps in the editor), even when the cache is tiny or a standing policy means there
is no cache question; then it just offers **Quit** or **Keep working** and says what the policy
will do. *Keep working* is the default button. Closing a window where nothing was done is instant.

Only the cache folders (`previews`, `normalized`, `fields`, `thumbs`) are ever touched, never
renders or recipes, and never other files in a custom `cache_dir`. The same actions exist on the
command line: `moshpit-menagerie cache size | clear [--yes] | prune [--max-gb N] [--max-age-days N]`.

## Platform notes

- mpv is embedded by native window id, which needs X11. On Wayland the launcher sets
  `QT_QPA_PLATFORM=xcb` (XWayland) unless you set it yourself.
- libmpv crashes (segfault) once Qt has run unless `LC_NUMERIC` is `C`; the player sets it right
  before creating mpv.
- If python-mpv or libmpv cannot be loaded, the GUI still runs with a stand-in that tracks position
  and says why video is missing (also used by the tests: `MOSHPIT_MENAGERIE_NO_MPV=1`).
- Vector and transfer modes need ffglitch (Settings shows what is found).
