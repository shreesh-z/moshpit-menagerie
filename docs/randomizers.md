# Randomizers

Randomizers return a **recipe** and never render. Save it, read it, edit it, then
`moshpit-menagerie recipe run`. Every one is seeded: the same seed gives the same recipe, and the
same recipe gives a byte-identical glitched `.m4v` (tested for all five, with and without vector
modes). How a recipe was made is stored in its `[meta]` table.

| Command | Idea |
|---|---|
| `random dice` | 1-3 modes, parameters sampled from their declared ranges. `--wildness` blends between each default (0) and a uniform draw over the whole range (1). Modes that need a second clip appear only with `--partner`. If the dice pick `flow_warp` it is the only step. |
| `random markov` | The timeline is cut into segments (Dirichlet lengths); a Markov chain over modes picks each segment's mode. `--matrix FILE.toml` (`[bloom]` / `stutter = 0.7`) edits the transition weights; the matrix used is saved in `[meta]`. An optional `clean` state leaves a segment untouched. |
| `random logistic` | `x <- r x (1-x)`, one value per time slice, drives one parameter of one mode. `r < 3` settles on a steady level, 3 to ~3.45 alternates between two, then 4, 8 ... and from ~3.57 it is chaotic. `--r-end` sweeps `r` over the clip. |
| `random predator-prey` | Lotka-Volterra populations (RK4) rescaled to 0..1 become the intensity of one parameter: boom (glitch) and bust (clean). The recipe does not depend on the seed, because it is physics rather than dice; the seed only seeds the render. |
| `random mutate` | Gaussian jitter (`--sigma` x each parameter's range, clipped) plus an occasional mode swap (`--p-swap`); regions are kept and the render seed is redrawn. `--count 4` writes `m.1.toml` ... `m.4.toml` for the GUI's side-by-side view. |

## Intensity-driven recipes (`logistic`, `predator-prey`)

Slices below `--threshold` stay clean. The others set the mode's intensity parameter to
`lo + v * depth * (hi - lo)` of its declared range, limited to that slice's time range. "More
intensity" must mean "bigger number", so each mode has a default parameter (`bloom` -> `repeats`,
`drift` -> `dx`, `vortex` -> `strength`, ...; see `modes/random/envelope.py`). Pass `--param` to
pick another. Modes without a numeric range (e.g. `mirror`) or that render the whole video
(`flow_warp`) are rejected with a message saying so.

Steps are written latest slice first. Frame modes change the clip's length and every step's
regions are in seconds, so applying an early slice first would shift all the later ones.

Parameters that add frames (`bloom` `repeats`, `hold_and_bleed` `burst_len`, `pulse` `depth`) are
capped: one slice adds at most `--max-growth` slices' worth of frames (default 1.0), and
the intensity spans the minimum to that cap (`--depth` does not apply to them). The result stays
under `1 + max_growth` times the input length. `bloom` slices also start at frame 0, so even a
slice shorter than bloom's default `frame_index` does something. `pulse` adds `depth` frames *per
pulse*, so its cap bounds each pulse rather than the whole slice.

## Things to know

- Step order matters: consecutive steps of the same kind run together (see the pipeline notes),
  so a markov timeline of many short vector steps is one ffedit pass.
- `melt` asks the normalizer for I-frames every `gop` frames; if any step is `melt`, every other
  step then runs on a stream that has them.
- Random numbers are drawn in a fixed pattern (two per parameter), so changing one mode's
  defaults does not shift the parameters of the others.
