"""GPU / hardware-acceleration detection.

We parse ``ffmpeg -hwaccels``, ``-encoders`` and ``-filters`` once and condense
the result into a :class:`HwProfile`.  Backend priority is
``cuda`` (NVIDIA) → ``vaapi`` / ``qsv`` (Intel iGPU) → ``cpu``.  AMD is not
special-cased; the :class:`Backend` names stay generic so it can be added later.

Devices are always enumerated (``nvidia-smi -L``, ``/dev/dri/renderD*``) so the
user can pin one; we never assume ``renderD128`` is the right card.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from moshpit_menagerie.core.config import GPU_BACKENDS, Config, load_config
from moshpit_menagerie.core.runner import RunnerError, run

DRM_DIR = Path("/dev/dri")
SYSFS_DRM = Path("/sys/class/drm")
PCI_VENDORS = {"0x10de": "NVIDIA", "0x8086": "Intel", "0x1002": "AMD"}

NVENC_ENCODERS = ("h264_nvenc", "hevc_nvenc", "av1_nvenc")
VAAPI_ENCODERS = ("h264_vaapi", "hevc_vaapi", "av1_vaapi")
QSV_ENCODERS = ("h264_qsv", "hevc_qsv", "av1_qsv")


@dataclass(frozen=True)
class GpuDevice:
    """One physical GPU / render node."""

    kind: str  # "nvidia" or "render-node"
    ident: str  # NVIDIA index ("0") or node path ("/dev/dri/renderD129")
    description: str


@dataclass(frozen=True)
class Gpu:
    """Result of an optional Python-side GPU library probe."""

    available: bool
    detail: str


@dataclass(frozen=True)
class HwProfile:
    """What this machine can do, as seen through ffmpeg."""

    backend: str  # resolved: cuda | vaapi | qsv | cpu
    hwaccels: frozenset[str] = frozenset()
    encoders: frozenset[str] = frozenset()
    filters: frozenset[str] = frozenset()
    devices: tuple[GpuDevice, ...] = ()
    pinned_device: str = ""
    notes: tuple[str, ...] = field(default=())

    def has_encoder(self, name: str) -> bool:
        return name in self.encoders

    def has_filter(self, name: str) -> bool:
        return name in self.filters


# --------------------------------------------------------------------------- parsing


def parse_hwaccels(text: str) -> frozenset[str]:
    """Parse the output of ``ffmpeg -hwaccels``."""
    lines = text.strip().splitlines()
    names = [ln.strip() for ln in lines[1:] if ln.strip()]  # first line is a header
    return frozenset(names)


def parse_table(text: str) -> frozenset[str]:
    """Parse ``ffmpeg -encoders`` / ``-filters``: name is the 2nd column of each row."""
    row = re.compile(r"^\s*([A-Z.]{2,6})\s+(\S+)\s")
    names = set()
    for line in text.splitlines():
        match = row.match(line)
        if match and "=" not in match.group(2):
            names.add(match.group(2))
    return frozenset(names)


def parse_nvidia_smi(text: str) -> list[GpuDevice]:
    """Parse ``nvidia-smi -L`` lines like ``GPU 0: NVIDIA ... (UUID: ...)``."""
    devices = []
    for match in re.finditer(r"^GPU (\d+): (.+?)(?: \(UUID:.*\))?$", text, re.MULTILINE):
        devices.append(GpuDevice("nvidia", match.group(1), match.group(2)))
    return devices


# ------------------------------------------------------------------------ enumeration


def list_devices() -> list[GpuDevice]:
    """Enumerate NVIDIA GPUs and DRM render nodes."""
    devices = _nvidia_devices()
    for node in sorted(DRM_DIR.glob("renderD*")):
        devices.append(GpuDevice("render-node", str(node), _render_node_vendor(node)))
    return devices


def _nvidia_devices() -> list[GpuDevice]:
    try:
        result = run(["nvidia-smi", "-L"], check=False)
    except RunnerError:
        return []  # nvidia-smi not installed: simply no NVIDIA GPU
    return parse_nvidia_smi(result.stdout) if result.returncode == 0 else []


def _render_node_vendor(node: Path) -> str:
    """Name the vendor of a render node via sysfs (e.g. ``Intel``)."""
    vendor_file = SYSFS_DRM / node.name / "device" / "vendor"
    try:
        vendor_id = vendor_file.read_text().strip()
    except OSError:
        return "unknown vendor"
    return PCI_VENDORS.get(vendor_id, f"vendor {vendor_id}")


# ---------------------------------------------------------------------------- profile


_CACHE: dict[tuple[str, str, str], HwProfile] = {}


def clear_cache() -> None:
    """Forget cached profiles (call after the GPU settings change)."""
    _CACHE.clear()


def detect(config: Config | None = None, ffmpeg: str = "ffmpeg") -> HwProfile:
    """Probe ffmpeg and the system, then resolve the backend (cached per backend/device).

    ``config.gpu_backend`` other than ``auto`` forces the backend; if the forced
    backend is unusable the profile falls back to ``cpu`` and says why in
    ``notes`` (we never crash on missing hardware).
    """
    config = config or load_config()
    key = (ffmpeg, config.gpu_backend, config.gpu_device)
    if key in _CACHE:
        return _CACHE[key]
    hwaccels = parse_hwaccels(_ffmpeg_text(ffmpeg, "-hwaccels"))
    encoders = parse_table(_ffmpeg_text(ffmpeg, "-encoders"))
    filters = parse_table(_ffmpeg_text(ffmpeg, "-filters"))
    devices = tuple(list_devices())
    backend, notes = choose_backend(config.gpu_backend, hwaccels, encoders, devices)
    profile = HwProfile(backend, hwaccels, encoders, filters, devices, config.gpu_device, notes)
    _CACHE[key] = profile
    return profile


def choose_backend(
    requested: str,
    hwaccels: frozenset[str],
    encoders: frozenset[str],
    devices: tuple[GpuDevice, ...],
) -> tuple[str, tuple[str, ...]]:
    """Pick ``cuda`` → ``vaapi`` → ``qsv`` → ``cpu`` (or honour ``requested``)."""
    usable = {
        "cuda": _cuda_usable(hwaccels, encoders, devices),
        "vaapi": "vaapi" in hwaccels and any(d.kind == "render-node" for d in devices),
        "qsv": "qsv" in hwaccels and any(d.kind == "render-node" for d in devices),
        "cpu": True,
    }
    if requested not in GPU_BACKENDS:
        return "cpu", (f"Unknown gpu_backend {requested!r}; using cpu.",)
    if requested != "auto":
        if usable[requested]:
            return requested, ()
        return "cpu", (f"gpu_backend={requested} is not usable on this machine; using cpu.",)
    for backend in ("cuda", "vaapi", "qsv"):
        if usable[backend]:
            return backend, ()
    return "cpu", ()


def _cuda_usable(
    hwaccels: frozenset[str], encoders: frozenset[str], devices: tuple[GpuDevice, ...]
) -> bool:
    # ffmpeg lists "cuda" whenever it is compiled in, even with no GPU present,
    # so also require a real NVIDIA device and an NVENC encoder.
    has_gpu = any(d.kind == "nvidia" for d in devices)
    return "cuda" in hwaccels and has_gpu and any(e in encoders for e in NVENC_ENCODERS)


def _ffmpeg_text(ffmpeg: str, flag: str) -> str:
    try:
        return run([ffmpeg, "-hide_banner", flag], check=False).stdout
    except RunnerError:
        return ""


# ------------------------------------------------------------- optional python probes


def probe_torch_cuda() -> Gpu:
    """Is ``torch`` installed with a working CUDA device?"""
    try:
        import torch
    except ImportError:
        return Gpu(False, "torch is not installed")
    if not torch.cuda.is_available():
        return Gpu(False, f"torch {torch.__version__} has no CUDA device")
    return Gpu(True, f"torch {torch.__version__}, {torch.cuda.get_device_name(0)}")


def probe_cv2_cuda() -> tuple[Gpu, Gpu]:
    """Return ``(cv2 CUDA, NVIDIA optical flow)`` availability."""
    try:
        import cv2
    except ImportError:
        missing = Gpu(False, "opencv (cv2) is not installed")
        return missing, missing
    if not hasattr(cv2, "cuda"):
        built = Gpu(False, f"cv2 {cv2.__version__} was built without CUDA")
        return built, built
    try:
        count = int(cv2.cuda.getCudaEnabledDeviceCount())
    except cv2.error:
        count = 0
    if count == 0:
        return Gpu(False, f"cv2 {cv2.__version__}: no CUDA devices"), Gpu(False, "needs cv2 CUDA")
    nvof = hasattr(cv2.cuda, "NvidiaOpticalFlow_2_0")
    nvof_detail = "NvidiaOpticalFlow_2_0 present" if nvof else "cv2 built without NVOF"
    return Gpu(True, f"cv2 {cv2.__version__}, {count} device(s)"), Gpu(nvof, nvof_detail)


# ------------------------------------------------------------------ device selection


def nvidia_index(profile: HwProfile) -> str:
    """NVIDIA device index to use: the pinned one if numeric, else the first GPU."""
    if profile.pinned_device.isdigit():
        return profile.pinned_device
    for device in profile.devices:
        if device.kind == "nvidia":
            return device.ident
    return "0"


def render_node(profile: HwProfile) -> str | None:
    """DRM render node for VAAPI/QSV.

    Uses the pinned node if one was configured; otherwise the first non-NVIDIA
    node (the NVIDIA node cannot do VAAPI); otherwise any node.
    """
    if profile.pinned_device.startswith("/dev/dri/"):
        return profile.pinned_device
    nodes = [d for d in profile.devices if d.kind == "render-node"]
    preferred = [d for d in nodes if d.description != "NVIDIA"]
    chosen = preferred or nodes
    return chosen[0].ident if chosen else None
