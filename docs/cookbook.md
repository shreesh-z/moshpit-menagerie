# Recipes cookbook

Every command here was run on a generated test clip. Replace `in.mp4` with your own footage.
Seeds make the "random" parts repeatable; each render writes `<output>.recipe.toml` beside it.
Footage with texture and movement shows the most (flat graphics hide motion tricks).

## One mode, one command

```
# The image stops refreshing: colours slide and drip along the next motion
moshpit-menagerie run melt in.mp4 -o melt.mp4 --seed 1 -p gop=30

# From 2 s to 4 s, repeat one P-frame 40 times: the picture sinks in one direction
moshpit-menagerie run bloom in.mp4 -o bloom.mp4 --seed 1 --region 2:4 -p repeats=40

# Freeze for 20 frames, then release a burst of 25 repeats of the next motion
moshpit-menagerie run hold_and_bleed in.mp4 -o hb.mp4 --seed 1 -p hold_len=20 -p burst_len=25

# Rhythmic P-frame repeats on a 128 BPM grid, eighth-note pulses, a little swing
moshpit-menagerie run pulse in.mp4 -o pulse.mp4 --seed 1 -p bpm=128 -p division=2 -p swing=0.2
```

## Two clips

```
# A's picture, B's motion
moshpit-menagerie run cross_mosh a.mp4 -o cm.mp4 --seed 1 -p clip_b=b.mp4

# Borrow B's codec motion vectors for A (needs ffglitch); weight 1 = all B
moshpit-menagerie run transfer a.mp4 -o tr.mp4 --seed 1 -p source=b.mp4 -p weight=0.8

# Save a clip's motion once, reuse it as often as you like
moshpit-menagerie extract b.mp4 -o b.npz --overlay b_vectors.mp4
moshpit-menagerie run transfer a.mp4 -o tr.mp4 -p source=b.npz

# Not MPEG-4 at all: warp A's frames by B's optical flow, with feedback
moshpit-menagerie run flow_warp a.mp4 -o fw.mp4 --seed 1 -p source=b.mp4 -p feedback=0.92
```

## Motion-vector edits (need ffglitch)

```
moshpit-menagerie run vortex in.mp4 -o v.mp4 -p type=rotation -p strength=6
moshpit-menagerie run viscous in.mp4 -o visc.mp4 -p window=12     # motion smeared over time
moshpit-menagerie run noise_flow in.mp4 -o nf.mp4 -p amplitude=8 -p scale=3
moshpit-menagerie run mirror in.mp4 -o mir.mp4 -p symmetry=quad
```

## Chain modes in a recipe

`run` takes one mode; a recipe holds as many steps as you like, each limited to its own time
ranges. Save this as `two.toml`:

```toml
version = 1
seed = 7

[output]
codec = "h264"
quality = 20

[[input]]
role = "input"
path = "in.mp4"

[[step]]
mode = "bloom"
[step.params]
regions = [[1.0, 2.5]]
repeats = 30

[[step]]
mode = "vortex"
[step.params]
regions = [[3.0, 5.0]]
type = "sink"
strength = 8.0
```

```
moshpit-menagerie recipe run two.toml -o two.mp4
```

Steps of the same kind (frame edits, vector edits) run together; the kinds run in the order they
appear. `flow_warp` renders the whole video and must be the only step.

## Let chance decide

```
moshpit-menagerie random dice in.mp4 -o roll.toml --seed 7 --regions
moshpit-menagerie recipe run roll.toml -o roll.mp4

# Intensity follows a predator-prey cycle: boom (glitch), bust (clean)
moshpit-menagerie random predator-prey in.mp4 -o cycle.toml --mode bloom

# Four mutants of a recipe you like, to pick from
moshpit-menagerie random mutate roll.toml -o child.toml --count 4
```

See [Randomizers](randomizers.md) for all five.

## Make it repeatable, share it

A recipe file records the mode, parameters, seed, regions, the sha256 of the inputs and the tool
versions. The same recipe on the same inputs gives a byte-identical glitched stream.
`moshpit-menagerie recipe run --proxy` renders on the 480p proxy for a fast check.

## Output for further editing

Pick the codec and quality in the GUI (or in the recipe's `[output]` table): H.264 / HEVC / AV1
use NVENC when available. `ffv1` writes lossless Matroska (`.mkv`) for grading or layering in an
editor.
