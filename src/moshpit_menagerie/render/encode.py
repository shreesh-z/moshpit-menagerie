"""Final-encode presets, chosen from the hardware profile.

Order of preference for lossy output: NVENC (cuda backend) -> VAAPI (vaapi
backend) -> software (libx264 / libx265 / libsvtav1).  ``ffv1`` is a lossless
intermediate for further editing.  Every preset is video-only (``-an`` is added by
the caller).

``quality`` is a constant-quality value on the usual "lower is better" scale
(CRF / CQ / QP).
"""

from __future__ import annotations

from dataclasses import dataclass

from moshpit_menagerie.core import hw
from moshpit_menagerie.core.hw import HwProfile

CODECS = ("h264", "hevc", "av1", "ffv1")
DEFAULT_QUALITY = 20

_NVENC = {"h264": "h264_nvenc", "hevc": "hevc_nvenc", "av1": "av1_nvenc"}
_VAAPI = {"h264": "h264_vaapi", "hevc": "hevc_vaapi", "av1": "av1_vaapi"}
_SOFTWARE = {"h264": "libx264", "hevc": "libx265", "av1": "libsvtav1", "ffv1": "ffv1"}


class EncodeError(ValueError):
    """No usable encoder for the request."""


@dataclass(frozen=True)
class Preset:
    """Everything ffmpeg needs to encode the final file."""

    name: str
    encoder: str
    is_hardware: bool
    container: str  # file extension without the dot
    input_args: tuple[str, ...] = ()  # placed before ``-i``
    filters: tuple[str, ...] = ()  # joined into ``-vf``
    codec_args: tuple[str, ...] = ()  # placed after the filters

    def output_args(self) -> list[str]:
        """Arguments that go between the input and the output path."""
        args: list[str] = ["-an"]  # audio is dropped everywhere in this project
        if self.filters:
            args += ["-vf", ",".join(self.filters)]
        return [*args, *self.codec_args]


def choose_preset(
    profile: HwProfile, codec: str = "h264", quality: int = DEFAULT_QUALITY
) -> Preset:
    """Best preset for ``codec`` on this machine (hardware first, then software)."""
    if codec not in CODECS:
        raise EncodeError(f"Unknown codec {codec!r}; choose one of: {', '.join(CODECS)}.")
    if codec != "ffv1":
        if profile.backend == "cuda" and profile.has_encoder(_NVENC[codec]):
            return _nvenc(profile, codec, quality)
        node = hw.render_node(profile)
        if profile.backend == "vaapi" and profile.has_encoder(_VAAPI[codec]) and node:
            return _vaapi(codec, quality, node)
    return software_preset(profile, codec, quality)


def software_preset(
    profile: HwProfile, codec: str = "h264", quality: int = DEFAULT_QUALITY
) -> Preset:
    """CPU-only preset (also the fallback when a hardware encode fails)."""
    encoder = _SOFTWARE[codec]
    if not profile.has_encoder(encoder):
        raise EncodeError(
            f"ffmpeg has no {encoder} encoder. Install a full ffmpeg build "
            "(Arch: `sudo pacman -S ffmpeg`) or pick another --codec."
        )
    if codec == "ffv1":
        args: tuple[str, ...] = (
            "-c:v",
            "ffv1",
            "-level",
            "3",
            "-g",
            "1",
            "-slicecrc",
            "1",
            "-pix_fmt",
            "yuv420p",
        )
        return Preset("ffv1 (lossless)", encoder, False, "mkv", codec_args=args)
    if codec == "av1":
        args = ("-c:v", encoder, "-crf", str(quality + 10), "-preset", "8", "-pix_fmt", "yuv420p")
    else:
        args = ("-c:v", encoder, "-crf", str(quality), "-preset", "medium", "-pix_fmt", "yuv420p")
    return Preset(f"{encoder} (cpu)", encoder, False, "mp4", codec_args=(*args, *_MP4))


_MP4 = ("-movflags", "+faststart")


def _nvenc(profile: HwProfile, codec: str, quality: int) -> Preset:
    encoder = _NVENC[codec]
    args = (
        "-c:v", encoder, "-gpu", hw.nvidia_index(profile),
        "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(quality), "-b:v", "0",
        "-pix_fmt", "yuv420p", *_MP4,
    )  # fmt: skip
    return Preset(f"{encoder} (NVENC)", encoder, True, "mp4", codec_args=args)


def _vaapi(codec: str, quality: int, node: str) -> Preset:
    encoder = _VAAPI[codec]
    return Preset(
        f"{encoder} (VAAPI)",
        encoder,
        True,
        "mp4",
        input_args=("-vaapi_device", node),
        filters=("format=nv12", "hwupload"),
        codec_args=("-c:v", encoder, "-qp", str(quality), *_MP4),
    )
