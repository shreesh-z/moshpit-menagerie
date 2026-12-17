"""Example renders of every mode: the docs gallery and the GUI's first-run tutorial share this.

Each mode is rendered once on a short sample clip (clip A, with clip B as the partner for the
modes that take a second clip) and written as a small looping WebM.  ``scripts/gallery.py``
builds the docs gallery from it; the GUI's welcome window seeds a per-user folder
(``$XDG_DATA_HOME/moshpit-menagerie/gallery``) in the background and plays the files from there.

A ``manifest.json`` next to the videos records what each file was made from (clip hashes,
parameters, ffmpeg version, width), so a file is rendered again only when one of those changed
and is otherwise reused.  Files are written under a temporary name and renamed, so a cancelled
or crashed render never leaves a half-written video behind.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from moshpit_menagerie.core import pipeline, tools
from moshpit_menagerie.core.cache import full_sha256
from moshpit_menagerie.core.recipe import Step
from moshpit_menagerie.core.runner import RunnerError, run
from moshpit_menagerie.modes.base import Mode, all_modes

log = logging.getLogger("moshpit_menagerie.core.gallery")

APP_NAME = "moshpit-menagerie"
SECONDS = 5
WIDTH = 512  # default width of the WebM files (the native clip size: no downscale)
SEED = 1
ORIGINAL = "original"  # the file name (stem) of the unmoshed clip
MANIFEST = "manifest.json"
MANIFEST_VERSION = 1
# Categories in the order a tutorial walks through them (the random category has no modes).
CATEGORY_ORDER = ("classic", "vector", "transfer")

# What to show for each mode: strong enough to see in a 5 s loop, from its declared ranges.
SHOWCASE: dict[str, dict[str, Any]] = {
    "melt": {"gop": 20},
    "bloom": {"frame_index": 30, "repeats": 45},
    "hold_and_bleed": {"hold_len": 20, "burst_len": 25, "play_len": 20, "cycles": 2},
    "pulse": {"bpm": 150.0, "division": 2, "swing": 0.2, "depth": 6},
    "stutter": {"window": 8, "swap_prob": 0.9},
    "cross_mosh": {"regions": [[3.0, 8.0]]},  # A plays unchanged first, then B takes over
    "splice_swap": {"p_mix": 0.5},
    "vortex": {"type": "rotation", "strength": 8.0},
    "noise_flow": {"amplitude": 10.0, "scale": 3.0},
    "drift": {"dx": 6.0, "dy": -2.0},
    "viscous": {"window": 20},
    "inertia": {"beta": 0.95},
    "mirror": {"symmetry": "quad"},
    "quantize": {"n_dirs": 4, "mag_step": 8.0},
    "sink_rise": {"axis": "both", "scale": 3.0},
    "transfer": {"weight": 1.0, "gain": 2.0},
    "flow_transfer": {"weight": 1.0, "gain": 2.0},
    "flow_warp": {"strength": 1.5, "feedback": 0.93},
}
PARTNER_PARAMS = {"cross_mosh": "clip_b", "splice_swap": "clip_b", "transfer": "source",
                  "flow_transfer": "source", "flow_warp": "source"}  # fmt: skip

CLIP_A = "128+60*sin(X/9+T*3)*cos(Y/7-T*2)+40*sin((X+Y)/23+T)"
CLIP_B = "128+70*sin((X-T*60)/11)*cos((Y+T*40)/13)"

ReadyCallback = Callable[[str], None]  # called with the example's name when its file is ready


def gallery_dir() -> Path:
    """``$XDG_DATA_HOME/moshpit-menagerie/gallery`` (default ``~/.local/share/...``)."""
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / APP_NAME / "gallery"


def bundled_clips() -> tuple[Path, Path] | None:
    """The sample clips shipped inside the package (clip A, partner clip B), if present."""
    folder = Path(__file__).resolve().parent.parent / "examples"
    clip, partner = folder / "a.mp4", folder / "b.mp4"
    return (clip, partner) if clip.is_file() and partner.is_file() else None


def example_modes() -> list[Mode]:
    """Every mode that has an example, grouped by category (classic, vector, transfer)."""
    modes = [m for m in all_modes() if m.category in CATEGORY_ORDER]
    return sorted(modes, key=lambda m: CATEGORY_ORDER.index(m.category))  # stable: keeps names


def needs_ffedit(mode: Mode) -> bool:
    """True for modes that edit motion vectors with ffglitch's ``ffedit``."""
    return mode.category in ("vector", "transfer") and mode.name != "flow_warp"


def video_path(dest: Path, name: str) -> Path:
    """Where the example called ``name`` (a mode name or ``original``) lives in ``dest``."""
    return dest / f"{name}.webm"


# ------------------------------------------------------------------ making the videos


def clip_size(width: int) -> str:
    """16:9 size for a generated clip, height rounded to a multiple of 16 (512 -> 512x288)."""
    return f"{width}x{round(width * 9 / 16 / 16) * 16}"


def make_clip(path: Path, luma: str, chroma_phase: str, width: int = WIDTH) -> Path:
    """A moving, textured clip (``geq`` expressions) written as H.264."""
    ffmpeg = tools.require_tool("ffmpeg")
    source = (
        f"nullsrc=s={clip_size(width)}:r=25:d={SECONDS},geq=lum='{luma}':"
        f"cb=128+50*sin(X/31+T+{chroma_phase}):cr=128+50*cos(Y/29-T+{chroma_phase})"
    )
    run([ffmpeg.path, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", source,
         "-an", "-pix_fmt", "yuv420p", path])  # fmt: skip
    return path


def to_webm(
    source: Path, dest: Path, width: int = WIDTH, cancel: threading.Event | None = None
) -> None:
    """Looping-friendly VP9 (no audio), scaled to ``width`` pixels."""
    ffmpeg = tools.require_tool("ffmpeg")
    run([ffmpeg.path, "-hide_banner", "-v", "error", "-y", "-i", source, "-an",
         "-vf", f"scale={width}:-2", "-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "36",
         "-deadline", "good", "-cpu-used", "4", dest], cancel=cancel)  # fmt: skip


def params_for(mode: Mode, partner: Path) -> dict[str, Any]:
    """Default parameters, the showcase overrides, and the partner clip where one is needed."""
    params = mode.Params().to_dict() | SHOWCASE.get(mode.name, {})
    if mode.name in PARTNER_PARAMS:
        params[PARTNER_PARAMS[mode.name]] = str(partner)
    return params


def _publish(work: Path, name: str, out: Path, width: int, cancel: threading.Event | None) -> None:
    """Encode ``work/<name>.mp4`` to ``out/<name>.webm`` through a temporary name."""
    final = video_path(out, name)
    partial = out / f".{name}.part.webm"
    try:
        to_webm(work / f"{name}.mp4", partial, width, cancel)
        os.replace(partial, final)
    finally:
        partial.unlink(missing_ok=True)


def render_mode(
    mode: Mode,
    clip: Path,
    partner: Path,
    work: Path,
    out: Path,
    width: int = WIDTH,
    cancel: threading.Event | None = None,
) -> None:
    """Render ``mode`` on ``clip`` and write ``out/<mode>.webm`` (``work`` holds the MP4)."""
    recipe = pipeline.make_recipe(clip, [Step(mode.name, params_for(mode, partner))], seed=SEED)
    pipeline.execute(recipe, work / f"{mode.name}.mp4", cancel=cancel)
    _publish(work, mode.name, out, width, cancel)


def render_original(
    clip: Path, out: Path, width: int = WIDTH, cancel: threading.Event | None = None
) -> None:
    """Write ``out/original.webm``: the unmoshed clip, for comparison."""
    partial = out / f".{ORIGINAL}.part.webm"
    try:
        to_webm(clip, partial, width, cancel)
        os.replace(partial, video_path(out, ORIGINAL))
    finally:
        partial.unlink(missing_ok=True)


# ------------------------------------------------------------------ seeding a folder


@dataclass
class SeedResult:
    """What one :func:`seed_gallery` run did, by example name."""

    rendered: list[str] = field(default_factory=list)
    reused: list[str] = field(default_factory=list)  # already up to date
    unavailable: list[str] = field(default_factory=list)  # need ffedit, which was not found
    failed: dict[str, str] = field(default_factory=dict)  # name -> first line of the error
    cancelled: bool = False


def _read_manifest(dest: Path) -> dict[str, str]:
    try:
        data = json.loads((dest / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != MANIFEST_VERSION:
        return {}
    entries = data.get("entries", {})
    return {k: v for k, v in entries.items() if isinstance(k, str) and isinstance(v, str)}


def _write_manifest(dest: Path, entries: dict[str, str]) -> None:
    text = json.dumps({"version": MANIFEST_VERSION, "entries": entries}, indent=1)
    (dest / MANIFEST).write_text(text, encoding="utf-8")


def example_key(
    name: str, mode: Mode | None, clip_hash: str, partner_hash: str, width: int, ffmpeg: str
) -> str:
    """A digest of everything an example's video is made from."""
    params: dict[str, Any] = {}
    if mode is not None:
        params = params_for(mode, Path("partner"))
        if mode.name in PARTNER_PARAMS:
            params[PARTNER_PARAMS[mode.name]] = partner_hash  # the content, not the path
    parts = {"name": name, "params": params, "clip": clip_hash, "width": width,
             "ffmpeg": ffmpeg, "seed": SEED}  # fmt: skip
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def seed_gallery(
    dest: Path,
    clip: Path,
    partner: Path,
    modes: list[Mode],
    *,
    width: int = WIDTH,
    cancel: threading.Event | None = None,
    on_ready: ReadyCallback | None = None,
    on_failed: Callable[[str, str], None] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> SeedResult:
    """Make sure ``dest`` holds an up-to-date video of the original and of every mode.

    Examples that are already current are reported through ``on_ready`` at once (so a window
    can show them straight away) and are not rendered again.  A mode that fails is recorded in
    the result and reported through ``on_failed(name, message)``; the others still render.

    Parameters
    ----------
    dest
        The folder to fill (created if missing).
    clip, partner
        Clip A and the partner clip B.
    modes
        The modes to render, in the order they should appear.
    cancel
        Set it to stop: the running ffmpeg is terminated and the result has ``cancelled``.
    on_ready, on_failed, on_progress
        Callbacks, called on the calling thread: ``on_progress(done, total)`` after each example.
    """
    dest.mkdir(parents=True, exist_ok=True)
    result = SeedResult()
    entries = _read_manifest(dest)
    clip_hash, partner_hash = full_sha256(clip), full_sha256(partner)
    ffmpeg = tools.require_tool("ffmpeg")
    have_ffedit = tools.find_tool("ffedit") is not None
    jobs: list[tuple[str, Mode | None]] = [(ORIGINAL, None), *[(m.name, m) for m in modes]]
    with tempfile.TemporaryDirectory(prefix="moshpit-gallery-") as tmp:
        for done, (name, mode) in enumerate(jobs):
            if cancel is not None and cancel.is_set():
                result.cancelled = True
                break
            if on_progress is not None:
                on_progress(done, len(jobs))
            key = example_key(name, mode, clip_hash, partner_hash, width, ffmpeg.version)
            if entries.get(name) == key and video_path(dest, name).is_file():
                result.reused.append(name)
            elif mode is not None and needs_ffedit(mode) and not have_ffedit:
                result.unavailable.append(name)
                continue
            elif not _render_one(name, mode, clip, partner, Path(tmp), dest, width, cancel, result):
                if on_failed is not None and name in result.failed:
                    on_failed(name, result.failed[name])
                continue
            else:
                entries[name] = key
                _write_manifest(dest, entries)
            if on_ready is not None:
                on_ready(name)
    if on_progress is not None and not result.cancelled:
        on_progress(len(jobs), len(jobs))
    return result


def _render_one(
    name: str,
    mode: Mode | None,
    clip: Path,
    partner: Path,
    work: Path,
    dest: Path,
    width: int,
    cancel: threading.Event | None,
    result: SeedResult,
) -> bool:
    """Render one example; True on success, else the reason is in ``result``."""
    try:
        if mode is None:
            render_original(clip, dest, width, cancel)
        else:
            render_mode(mode, clip, partner, work, dest, width, cancel)
    except (RunnerError, OSError, ValueError) as exc:
        if cancel is not None and cancel.is_set():
            result.cancelled = True
            return False
        message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        log.warning("example %s could not be rendered: %s", name, message)
        result.failed[name] = message
        return False
    result.rendered.append(name)
    return True
