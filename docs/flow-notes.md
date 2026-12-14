# Optical flow, transfer and flow-warp notes

What was measured on this machine (RTX 4070 laptop, OpenCV 4.14 **without** CUDA, torch 2.12 +
CUDA 13, torchvision 0.27) and what was not.

## Convention and units (verified)

- An MPEG-4 vector says "copy from `p + v` in the previous frame", so the matching optical flow is
  the **backward flow from frame t to t-1**. `mv/flow.py` estimators all return that.
- Vectors are **half-pel**. On a clip of blurred noise panning 4 px right / 2 px down per frame,
  ffgac's vectors are `(8, 4)` everywhere and our pooled Farneback flow is `(8, 4)` too
  (`tests/test_flow.py`, with and without ffglitch). So sign, scale and pooling are right.
- Flat or striped regions (e.g. ffmpeg's `testsrc2`) give flow close to zero: the aperture problem.
  Flow-based transfer therefore looks best on textured footage.
- Pipeline: flow at ~288 px height -> average-pool to the target's 16x16 macroblock grid -> scale
  to target pixels -> x2 -> clip to the f_code range (f_code 6: -1024..1023).

## Backends (`flow_backend`, `auto` = first that works)

| Backend | Status here |
|---|---|
| `nvof` (OpenCV CUDA NVOF) | written to the OpenCV API, **untested**: this OpenCV has no CUDA |
| `cuda_farneback` | written to the OpenCV API, **untested**, same reason |
| `raft` (torchvision `raft_small`, CUDA) | tested once weights are cached (`-p allow_download=true` fetches ~4 MB from download.pytorch.org into `~/.cache/torch/hub`). On the textured pan it reads (7, 4) vs the true (8, 4) at the 288 px working size, and took 4.1 s vs 1.7 s for CPU Farneback on 50 frames: RAFT should win on complex, non-rigid motion, not on a plain pan |
| `farneback` (CPU) | tested; what `auto` picks here (about 12 frames/s at 512x288) |

A backend that is unavailable is skipped (one info line in `auto`, one warning if you asked for it
by name). A backend that fails mid-clip hands over to the next with one warning. To get the CUDA
OpenCV backends on Arch install `python-opencv-cuda` and use a venv with
`--system-site-packages` (the pip `cv2` shadows it otherwise).

## Modes

- `transfer`: source = video (its codec vectors, via ffgac + ffedit) or a saved `.npz`.
- `flow_transfer`: source = any video, optical flow instead of codec vectors.
- Both fit the source to the target (bilinear in space, `stretch`/`loop`/`pingpong` in time, where
  invalid frames such as the I-frame never dilute valid ones), then
  `mv' = (1-w)*mv_target + w*gain*mv_source` inside the `mask_*` rectangle and `regions`.
- `flow_warp`: no ffglitch, no MPEG-4. Buffer advection with `torch grid_sample` on CUDA, OpenCV
  `remap` on the CPU (the two agree to within rounding, tested). The source loops if shorter and
  `time_mode` is not offered here. It must be the only step of a recipe.
- Output sizes: `transfer`/`flow_transfer` go through the MPEG-4 normalizer, so the size is rounded
  to the macroblock grid (360 lines become 352). `flow_warp` keeps the target's size (rounded to
  even).
