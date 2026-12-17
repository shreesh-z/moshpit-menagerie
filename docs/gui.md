# The GUI

`moshpit-menagerie-gui [VIDEO ...]` (needs the `gui` extra: PySide6 and python-mpv, plus a system
`mpv`). Everything the GUI does is a call into the same core library as the CLI.

## Layout

| Area | What it does |
|---|---|
| **Media** (left) | Drop videos in, or Ctrl+O. Each clip has a thumbnail and two badges: `proxy ✓/✗` and `full ✓/✗` say whether its glitch-ready MPEG-4 version is already cached. Double-click loads a clip; items can be dragged onto a "source" or "clip_b" field. |
| **Player** (centre) | mpv embedded in the window. A segmented control switches between **Original** (the proxy), **Moshed** (the latest preview) and **Partner**; `B` flips Original/Moshed at the same position, `P` shows or hides the partner. Frame-step with ← / →. **Partner** (`P`) switches the viewer to the second clip a mode borrows from (see below). Portrait phone clips (stored landscape with a rotation flag) open upright and portrait. |
| **Timeline** (under the player) | One tick per frame of the video being shown: tall = I-frame, short = P-frame. Drag to make a region, drag a region's edge to resize it, right-click to delete, click to seek. Regions belong to the selected step. |
| **Moshing Recipe** (right) | At the top the **Partner clip** box (see below). **Add mosh effect** opens a searchable popup of effects grouped Classic / Vector / Transfer (group names in bold colour with a line between groups; search matches the displayed names only, best matches first; each row has a one-line "what it looks like"; vector and transfer effects are greyed out, with a tooltip, until ffedit is found). The Transfer group reads **Vector transfer** (the CLI's `transfer`), **Optical flow transfer** (`flow_transfer`), **Flow warp** (`flow_warp`); recipes and the CLI keep the real names. **Random** is a menu next to it (dice, Markov, logistic, predator-prey, mutate). The effects list shows each step's number, name, its non-default parameters and a region badge; drag rows to reorder, press Delete to remove, right-click for Duplicate / Move / Reset parameters / Remove, or use the small icon buttons above the list. Below it, the selected effect's parameters (header, description, a reset button on every changed value, units where the Doc gives one). This part gets all the spare height and scrolls as one region. Pinned under it: a small, collapsed-by-default **Output** section (seed with a dice button, codec with friendly names, quality slider where right = better, the output file with **Change...**) and the **Export** button with the output file name under it. **Copy as CLI command** is in the Recipe menu and the ⋯ menu. |
| **Jobs / Log** (bottom of the left column) | Under the media bin, in two tabs. Every slow task with a thin progress bar, a state chip, the elapsed time and small icon buttons (cancel, open folder, details). The pool is `min(cores // 2, 4)` wide (at least 2). Drag the thin line between the bin and the tabs to resize. |
| **Status line** | Always visible. Problems appear here (red) and in the job row, never in a modal dialog. |

## Preview first

Every edit (a slider, a region, a new step, the seed) restarts a 300 ms timer. When it fires the
recipe is rendered on the 480p proxy in a job and shown as **B**. A newer edit cancels an older
preview still running, and previews are cached, so undoing an edit is instant. The preview is
already the result you see on screen. **Export** (`R`) is always explicit: it renders the original resolution next to the clip in `moshpit-out/`,
with its `.recipe.toml`, and never overwrites an earlier render.

## Partner clips

Some effects (`cross_mosh`, `splice_swap`, Vector transfer, Optical flow transfer, `flow_warp`)
need a second clip. The **Partner clip** box is the first thing in the recipe panel:

- Pick a clip from the media bin, or **drop a video onto the box** (it is added to the bin; the main
  clip is not changed).
- Choosing a partner fills it into **every** effect whose own `clip_b` / `source` field is still
  empty (a field you set yourself is never overwritten). Adding an effect later fills it too.
- While some effect still has no partner the box is **accented** and says which effects are
  waiting. The preview does not start (the status line says it is paused) and Export refuses
  until every effect that needs a second clip has one.

The partner's 480p proxy is prepared in a background job, and **Partner** (`P`) in the
viewer switches to it at the same position. The A/B button (`B`) returns to the main clip, and a
newly finished preview leaves the partner view. The timeline shows the partner's frame structure
while it is on screen.

## Randomizers and Mutate

- **D** (or Random > Chaos dice) rolls a recipe. Each roll uses a fresh seed that shows in the Seed
  box, so a roll you like can be reproduced. Markov, logistic and predator-prey use the same
  buttons; a *partner clip* (drop-down) enables the modes that need a second clip.
- Without ffglitch the randomizers only offer classic modes, and say so in the status line.
- **M** opens the Mutate view: four mutants of the current recipe, previewed side by side. *Adopt*
  (or press 1-4, or Enter on the selected card) makes one the current recipe and the parent of four new mutants; *Mutate again*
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
| Space | play / pause | R | export |
| ← / → | step one frame | D | roll the dice |
| B | toggle A / B | M | mutate |
| Ctrl+O | open video | Ctrl+S | save recipe |
| Ctrl+Shift+O | open recipe | Ctrl+, | settings |

Plain-letter shortcuts do not fire while you are typing in a field.

## Accessibility

Controls are at least 36-48 px tall, keyboard focus is drawn with a thick ring, I-frames are
taller as well as differently coloured, regions can also be typed (`1.5:3, 6:8`), nothing blocks
the window while work runs, and **Reduce motion** (View menu or Settings) turns the busy bars into
plain text and stops mutant previews from autoplaying. One theme today, **calm**; the engine supports more
(see below). It is generated from one QSS template (`gui/theme.qss.tmpl`) and a
`Palette` of named colour roles per theme (`gui/theme.py`), so they cannot drift apart. The
timeline and other painted widgets read the same palette. Design rules: 1 px borders, a 2 px
focus ring, one primary button, flat/ghost buttons for toolbars, a
4/8/12/16/24 px spacing scale. The app font is the system default at the theme's size.

## Settings

A non-modal dialog (work goes on while it is open) with a sidebar of pages: **Appearance** (theme,
reduce motion), **ffglitch** (folder with live ✓/✗ for `ffgac`, `ffedit` and `fflive`, using the same lookup
the CLI uses; when something is missing it shows a link to ffglitch.org and the
`moshpit-menagerie config set ffglitch_dir ...` command), **GPU** (backend, device, and the list of detected
devices) and **Cache** (folder, policy, limits, a two-click *Clear cache*). Long paths are shortened in the
middle (the full text is in the tooltip and selectable), so the page never needs a sideways scrollbar.
Buttons: **Save** writes the same `config.toml` as `moshpit-menagerie config set`; **Restore defaults**
fills the form with the defaults (nothing is written until Save); **Close** (or Esc) leaves without saving,
and puts a live-previewed theme / reduce-motion change back. Reopening shows what is saved. The ffglitch
indicator in the status bar opens the ffglitch page.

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

## Toolbar, icons and the clock

A toolbar under the menu bar (View > Main toolbar hides it) holds Open video, Open recipe, Save
recipe | Roll dice, Mutate | Settings; Render stays the primary button in the recipe panel.
Icons are bundled [Lucide](https://lucide.dev) SVGs (ISC licence, `gui/icons/LICENSE`) tinted
with the theme's colours (`gui/icons.py`). The clock under the player shows the time and, below
it, the frame number (`frame 40 / 100`) in a fixed-width font. Every tooltip that names a
shortcut matches the real action (the old A/B tooltip said Tab; the key is `B`).

## Empty states, timeline and media bin

- **Empty video area:** until a clip is loaded the player shows an icon, "Drop a video here or press
  Ctrl+O" and an Open button (and "Preparing <clip>..." while the first proxy is built). Drops work
  on this page; the video itself is a native mpv window that cannot accept drops, so once a clip is
  loaded drop onto the media bin instead.
- **Timeline:** a time ruler (labels and ticks chosen from the width), a playhead with a handle on
  top, region edges with grab bars, a hover label (`00:02.00 · frame 50 · P-frame`), and a legend of
  swatch chips (shape + colour + name). With the strip focused, Home / End jump to the start / end.
- **Media bin:** one tile per clip: 16:9 thumbnail, name (elided in the middle), `4.0 s · 480x270 ·
  25 fps`, `Proxy` / `Full` chips (check icon = prepared, dash = built when first needed) and
  SOURCE / PARTNER tags on the clips in use. Enter loads; Delete (or right-click > Remove from bin)
  removes a clip from the bin only, never from disk; the menu also has Use as partner and Reveal in
  file manager. An empty bin shows a dashed "Drop videos here" zone.

## Jobs, Log and the status bar

- **Jobs tab:** shows what you started (render, preview, mutant, random, save, prepare, partner);
  thumbnail and cache checks ("inspect") are hidden unless **Background tasks** is ticked. A
  new preview replaces the finished ones, **Clear finished** empties the table (running jobs stay).
  Each row is one compact line: a short title, a thin progress bar, a state chip (`queued`,
  `running`, `done`, `failed`, `cancelled`, always a word), the elapsed time (hover for
  `~0:30 left` once the percentage is known; hover the chip for the message) and small icon buttons
  for Cancel / Open folder. A failed job gets **Details** (the "i" button): a non-modal window with the whole error and the command that
  failed, selectable, with Copy.
- **Log tab** (next to Jobs; View > Jobs / Log raise them): every command the runner executes
  (`run: ffmpeg ...`) and the warnings, last 2000 lines.
- **Status bar:** the message on the left (plain info messages fall back to "Ready." after about 6 s;
  errors and results stay until the next action); on the right `ffglitch found/missing` (click:
  Settings), the GPU backend in use (`CUDA · RTX 4070 Laptop GPU`, `CPU`...) and the number of running jobs
  with a mini progress bar. At 1280x720 (1080p at 1.5x) the window still fits: Jobs and Log sit under the
  media bin and several minimum sizes were trimmed.

## Undo, title, layout, recent files and Help

- **Undo / redo** (Edit menu, Ctrl+Z / Ctrl+Shift+Z or Ctrl+Y): add, remove, move, duplicate and reorder steps,
  parameter and region edits, seed / codec / quality, dice and other randomizer results, an adopted mutant and
  an opened recipe each take one step. A slider drag (edits of one parameter in quick succession) is
  one step. The preview follows every undo. Opening a different clip starts a new history.
- **Window title:** `<clip> — <recipe file or "unsaved recipe">* — Moshpit Menagerie`; the `*` shows edits that
  are not in the saved recipe (saving, or undoing back to the saved state, clears it).
- **Layout:** the window size and position, the splitter sizes (including the media bin / Jobs split) are
  remembered in `$XDG_STATE_HOME/moshpit-menagerie/ui_state.json` (default `~/.local/state/...`); a
  damaged file is ignored. File > Open recent video / Open recent recipe list the last 10 (missing files
  disappear).
- **Help:** Documentation (F1, opens the docs on GitHub), Keyboard shortcuts (Ctrl+/, a non-modal list
  generated from the registered actions each time it opens, so it cannot go stale), Run diagnostics (the
  `doctor` checks as selectable text, with Copy) and About (version, GPL-3.0-or-later, link to the source
  and to ffglitch.org, which is a separate project).
- **Plain keys in fields:** Space, B, P, R, D, M and the arrow keys are window shortcuts, but typing or
  navigating in a text box, number box, drop-down or list never triggers them (a focused button still
  presses with Space).

## The Mutate view

The header shows the round and the parent seed. Each card has a number chip (1-4), its preview and
**only what changed from the parent** (`1  Bloom: repeats 30 → 41`, a swapped mode `2  Stutter → Pulse`,
a new `seed`). The card under the mouse has a light border; the keyboard-selected card (Left / Right, or
click) has an accent border and the only primary **Adopt** button. Enter adopts the selected card.

The quit dialog is now a headline plus at most two short sentences; what "Remember my cache choice"
does is in its tooltip.

## Examples and tutorial window

The first time you start the GUI (and on every start until you tick **Do not show on
startup**) a window opens with a short tutorial page, followed by one page per effect: its
name, what it looks like, and a looping example video made from the two sample clips that ship
with the program. **Next** and **Back** (or the Right and Left keys) move through the pages.
Effects that take a second clip say so. **Help > Examples and tutorial** opens the window at any
time, whatever the checkbox says.

The videos are not shipped; they are rendered by your own copy of the program, in the
background (a hidden job of kind `gallery`), one effect at a time, the first time the window
opens. A page whose video is not ready says "Rendering this example" and fills in when it is.
The files are kept in `$XDG_DATA_HOME/moshpit-menagerie/gallery/` (about 16 MB), with a
`manifest.json` recording what each was made from. Later sessions reuse them and only render
again what changed (a different clip, parameters, ffmpeg version). The vector and transfer
effects need ffglitch's `ffedit`; without it their pages say so. Deleting the folder is safe: it
is rebuilt the next time the window opens. The same renders (`core/gallery.py`) build the docs
gallery through `scripts/gallery.py`. The choice is stored as `welcome_hidden` in
`ui_state.json`.
