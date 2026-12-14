# GPU notes

The toolkit works on a CPU alone. A GPU speeds up decoding, scaling, encoding and optical flow.
Priority is **NVIDIA (CUDA)**, then **Intel (VAAPI / QSV)**, then the CPU. AMD has no dedicated
code; the backend interface is generic. `moshpit-menagerie doctor` shows what was found and what
to install.

## What runs where

| Stage | NVIDIA | Intel iGPU | CPU |
|---|---|---|---|
| Decode + scale (normalize, analysis) | NVDEC + `scale_cuda` | VAAPI / QSV | software |
| Final encode | `h264_nvenc` / `hevc_nvenc` / `av1_nvenc` when ffmpeg has them (`-preset p5 -tune hq -rc vbr -cq N`) | `h264_vaapi` / `hevc_vaapi` | `libx264` / `libsvtav1`, or FFV1 |
| Optical flow | OpenCV CUDA NVOF, CUDA Farneback, torch RAFT | not used | OpenCV Farneback |
| `flow_warp` | torch `grid_sample` on CUDA | not used | OpenCV `remap` |
| ffglitch (ffgac / ffedit) | not used | not used | always CPU |

Frames are downloaded to system memory before they go into `ffgac`, which encodes on the CPU.
Clips that carry a rotation flag (portrait phone footage) decode on the CPU, because the GPU
scalers ignore that flag.

Every GPU path is tried, and on failure the toolkit falls back to the CPU with **one** warning; it
does not crash.

## Intel iGPU (VAAPI / QSV)

The author has tested the VAAPI and QSV decode, scale and encode paths on an Intel iGPU. Optical
flow and `flow_warp` still run on the CPU on Intel, and ffglitch is CPU-only everywhere, so the
Intel gain is in normalizing, previews and the final encode. Clips with a rotation flag decode on
the CPU on every backend. If your driver stack differs (older iGPUs, `intel-media-driver` versus
`libva-intel-driver`), run `moshpit-menagerie doctor` and pin the backend with `gpu_backend` if
`auto` picks the wrong one.

## Choosing a device (hybrid laptops)

```
moshpit-menagerie config set gpu_backend cuda     # auto | cuda | vaapi | qsv | cpu
moshpit-menagerie config set gpu_device 0         # NVIDIA index, or /dev/dri/renderD129
```

Devices are enumerated from `nvidia-smi -L` and `/dev/dri/renderD*`. The render node numbers are
not stable between machines (on one laptop `renderD128` is the Intel chip and `renderD129` the
NVIDIA one), so nothing is hardcoded. The same settings are in the GUI under Settings.

## Python GPU libraries

| Extra | Gives you | Notes |
|---|---|---|
| `gpu-torch` | `flow_warp` on CUDA, RAFT flow | Install a CUDA build of torch. RAFT weights (about 4 MB) download only when you pass `-p allow_download=true`. |
| `gpu-cuda` | OpenCV for the NVOF / CUDA Farneback flow backends | The pip `opencv-python` wheel is built **without CUDA**. On Arch install the system package `python-opencv-cuda` and use a venv created with `--system-site-packages`. |

The CUDA OpenCV backends are written against the OpenCV API but have not been run on a CUDA build
of OpenCV by the author; `auto` skips them when OpenCV has no CUDA. See
[Optical flow and transfer](flow-notes.md) for measurements.

## Arch packages

`ffmpeg` (with NVENC support), `cuda` (for torch / OpenCV CUDA), `nvidia-utils` (for
`nvidia-smi`), `mpv` (GUI preview), `python-opencv-cuda` (optional). The `doctor` command prints
the matching hint next to every ✗.
