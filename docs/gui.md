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
