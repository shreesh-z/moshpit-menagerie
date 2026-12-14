from __future__ import annotations

from moshpit_menagerie.core import hw

HWACCELS = "Hardware acceleration methods:\ncuda\nvaapi\nqsv\n"
ENCODERS = """Encoders:
 V..... = Video
 ------
 V....D libx264              libx264 H.264
 V....D h264_nvenc           NVIDIA NVENC H.264 encoder
 V....D h264_vaapi           H.264 (VAAPI)
"""
FILTERS = """Filters:
 .. scale_cuda        V->V       GPU accelerated video resizer
 T. bwdif_cuda        V->V       Deinterlace CUDA frames
 T.. = Timeline support
"""
NVIDIA = "GPU 0: NVIDIA GeForce RTX 4070 Laptop GPU (UUID: GPU-abc)\n"


def test_parsers() -> None:
    assert hw.parse_hwaccels(HWACCELS) == {"cuda", "vaapi", "qsv"}
    assert hw.parse_table(ENCODERS) == {"libx264", "h264_nvenc", "h264_vaapi"}
    assert hw.parse_table(FILTERS) == {"scale_cuda", "bwdif_cuda"}
    (gpu,) = hw.parse_nvidia_smi(NVIDIA)
    assert gpu.ident == "0" and gpu.description == "NVIDIA GeForce RTX 4070 Laptop GPU"


def _devices(nvidia: bool, node: bool) -> tuple[hw.GpuDevice, ...]:
    found = []
    if nvidia:
        found.append(hw.GpuDevice("nvidia", "0", "RTX"))
    if node:
        found.append(hw.GpuDevice("render-node", "/dev/dri/renderD129", "Intel"))
    return tuple(found)


def test_backend_priority() -> None:
    accels, encs = hw.parse_hwaccels(HWACCELS), hw.parse_table(ENCODERS)
    assert hw.choose_backend("auto", accels, encs, _devices(True, True))[0] == "cuda"
    assert hw.choose_backend("auto", accels, encs, _devices(False, True))[0] == "vaapi"
    assert hw.choose_backend("auto", accels, encs, _devices(False, False))[0] == "cpu"


def test_forced_unusable_backend_falls_back_with_note() -> None:
    backend, notes = hw.choose_backend("cuda", frozenset(), frozenset(), ())
    assert backend == "cpu" and "not usable" in notes[0]
