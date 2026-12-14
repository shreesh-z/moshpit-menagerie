# Concepts

Datamoshing is not an effect applied to a picture; it is a change to the *instructions* the
picture is rebuilt from. Four ideas explain every mode.

## I-frames and P-frames

A compressed video is not a stack of pictures. Most frames are stored as **differences**:

- An **I-frame** (intra) is a complete picture, decodable on its own.
- A **P-frame** (predicted) says "take the previous decoded frame, copy these blocks from over
  there, then add this small correction".
- A **B-frame** predicts from both sides. The clips this toolkit works on have none, so the
  order of frames on disk is the order on screen.

A normalized clip has one I-frame at the start and P-frames after it (the `melt` mode asks for
more so it has some to remove).

## Macroblocks and motion vectors

The picture is cut into **macroblocks**, 16 x 16 pixels in MPEG-4 Part 2. For every macroblock in
a P-frame the encoder stores a **motion vector**: "this block looks like the block at
(+dx, +dy) in the previous frame". Vectors are in half-pixel units in this codec. The decoder does
the copying every frame, so a vector is a command that is executed again and again.

That is why sizes are rounded to multiples of 16 when a clip is normalized (360 lines become 352).

## Why moshing works

The decoder trusts its input. If you

- **delete an I-frame**, the next P-frames still say "move these blocks", but now they move blocks
  of the *wrong* picture, so the old picture smears along the new motion (`melt`);
- **repeat a P-frame**, its motion is applied again and again to the picture it just produced, so
  the image keeps sliding in one direction (`bloom`, `pulse`);
- **swap P-frames between clips**, one clip's motion drags the other clip's pixels
  (`cross_mosh`, `splice_swap`);
- **rewrite the vectors**, the picture follows whatever field you invent: a whirlpool, noise, a
  predator-prey cycle (the vector modes).

Nothing here adds pixels. All the colour and shape you see is real picture content being moved by
instructions that no longer match it.

## What this toolkit does to your file

1. **Normalize.** Any input becomes a glitch-ready MPEG-4 Part 2 elementary stream (`.m4v`):
   no B-frames, one I-frame, forced motion vectors, size on the 16-pixel grid. This is cached.
2. **Edit.** Either the frame list (classic modes, pure functions on frames) or the motion vectors
   (vector and transfer modes, through ffglitch's `ffedit`).
3. **Encode.** The edited stream is decoded and encoded to H.264, HEVC, AV1 or lossless FFV1,
   on the GPU when possible. Audio is dropped.

Everything is driven by one seeded random generator per job, so a recipe plus its seed is a
complete description of the result.
