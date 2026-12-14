from __future__ import annotations

import pytest

from moshpit_menagerie.core.hw import GpuDevice, HwProfile
from moshpit_menagerie.render.encode import EncodeError, choose_preset

ENCODERS = frozenset(
    {"libx264", "libx265", "libsvtav1", "ffv1", "h264_nvenc", "hevc_nvenc", "h264_vaapi"}
)
NODES = (GpuDevice("render-node", "/dev/dri/renderD128", "Intel"),)


def profile(backend: str, encoders: frozenset[str] = ENCODERS, pinned: str = "") -> HwProfile:
    devices = (GpuDevice("nvidia", "0", "RTX"), *NODES)
    return HwProfile(backend, encoders=encoders, devices=devices, pinned_device=pinned)


def test_cuda_prefers_nvenc_and_pins_device() -> None:
    preset = choose_preset(profile("cuda", pinned="1"), "h264", 22)
    assert preset.encoder == "h264_nvenc" and "-gpu" in preset.codec_args
    assert preset.codec_args[preset.codec_args.index("-gpu") + 1] == "1"
    assert preset.codec_args[preset.codec_args.index("-cq") + 1] == "22"


def test_vaapi_uses_render_node_and_hwupload() -> None:
    preset = choose_preset(profile("vaapi"), "h264")
    assert preset.encoder == "h264_vaapi"
    assert preset.input_args == ("-vaapi_device", "/dev/dri/renderD128")
    assert "hwupload" in preset.filters


def test_missing_hw_encoder_falls_back_to_software() -> None:
    assert choose_preset(profile("cuda"), "av1").encoder == "libsvtav1"  # no av1_nvenc listed


def test_ffv1_is_lossless_mkv_and_audio_is_dropped() -> None:
    preset = choose_preset(profile("cuda"), "ffv1")
    assert preset.container == "mkv" and not preset.is_hardware
    assert "-an" in preset.output_args()


def test_errors_are_readable() -> None:
    with pytest.raises(EncodeError, match="Unknown codec"):
        choose_preset(profile("cpu"), "vp9")
    with pytest.raises(EncodeError, match="libx264"):
        choose_preset(profile("cpu", frozenset()), "h264")
