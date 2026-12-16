"""Render every mode on a generated, textured test clip into ``docs/gallery/`` (small WebM files).

    python scripts/gallery.py [--out docs/gallery] [--only bloom --only vortex]
                              [--source A.mp4 --partner B.mp4] [--width 512]

For 1080p renders (promo files, not the docs gallery) pass ``--width 1920`` together with
1080p clips and a separate ``--out``: the width only scales the WebM files, so a 512x288
source would just be upscaled.  Expect much larger files and slower vector/transfer modes.

Your own clips are used when given, or when ``<out>/source/a.mp4`` and ``b.mp4`` exist (they
should be textured and moving, about 8 s at 25 fps, ideally 512x288).  Otherwise the test clip
is made with ffmpeg's ``geq`` filter (moving texture, so optical-flow and transfer modes have
something to work with).  The second clip is the partner for
``cross_mosh``, ``splice_swap`` and the transfer modes.  Vector and transfer modes are skipped
with a message when ffglitch's ``ffedit`` is not found.  The output is generated, git-ignored,
and linked from the docs only when it exists (``docs/gallery/index.md`` is written here).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path
from typing import Any

from moshpit_menagerie.core import pipeline, tools
from moshpit_menagerie.core.recipe import Step
from moshpit_menagerie.core.runner import RunnerError, run
from moshpit_menagerie.modes.base import Mode, all_modes


def clip_size(width: int) -> str:
    """16:9 size for a generated clip, height rounded to a multiple of 16 (512 -> 512x288)."""
    return f"{width}x{round(width * 9 / 16 / 16) * 16}"


SECONDS = 5
WIDTH = 512  # default width of the WebM files (the native clip size: no downscale)

# What to show for each mode: strong enough to see in a 5 s loop, from its declared ranges.
SHOWCASE: dict[str, dict[str, Any]] = {
    "melt": {"gop": 20},
    "bloom": {"frame_index": 30, "repeats": 45},
    "hold_and_bleed": {"hold_len": 20, "burst_len": 25, "play_len": 20, "cycles": 2},
    "pulse": {"bpm": 150.0, "division": 2, "swing": 0.2, "depth": 6},
    "stutter": {"window": 8, "swap_prob": 0.9},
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


def to_webm(source: Path, dest: Path, width: int = WIDTH) -> None:
    """Looping-friendly VP9 (no audio), scaled to ``width`` pixels."""
    ffmpeg = tools.require_tool("ffmpeg")
    run([ffmpeg.path, "-hide_banner", "-v", "error", "-y", "-i", source, "-an",
         "-vf", f"scale={width}:-2", "-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "36",
         "-deadline", "good", "-cpu-used", "4", dest])  # fmt: skip


def pick_clip(explicit: Path | None, default: Path) -> Path | None:
    """The explicit path (must exist), else ``default`` if it exists, else None (generate)."""
    if explicit is not None:
        if not explicit.is_file():
            raise SystemExit(f"clip not found: {explicit}")
        return explicit
    return default if default.is_file() else None


def params_for(mode: Mode, partner: Path) -> dict[str, Any]:
    """Default parameters, the showcase overrides, and the partner clip where one is needed."""
    params = mode.Params().to_dict() | SHOWCASE.get(mode.name, {})
    if mode.name in PARTNER_PARAMS:
        params[PARTNER_PARAMS[mode.name]] = str(partner)
    return params


def render_mode(
    mode: Mode, clip: Path, partner: Path, work: Path, out: Path, width: int = WIDTH
) -> None:
    recipe = pipeline.make_recipe(clip, [Step(mode.name, params_for(mode, partner))], seed=1)
    video = work / f"{mode.name}.mp4"
    pipeline.execute(recipe, video)
    to_webm(video, out / f"{mode.name}.webm", width)


def index_page(rendered: list[Mode]) -> str:
    lines = [
        "# Gallery",
        "",
        "Every mode on the same generated test clip (seed 1, the parameters in "
        "`scripts/gallery.py`). Rebuild with `python scripts/gallery.py`.",
        "",
        '<video src="original.webm" autoplay loop muted playsinline></video>',
        "",
        "*The original test clip.*",
        "",
    ]
    for mode in rendered:
        lines += [
            f"## [{mode.name}](../modes/{mode.name}.md)",
            "",
            f'<video src="{mode.name}.webm" autoplay loop muted playsinline></video>',
            "",
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, default=Path("docs/gallery"))
    parser.add_argument("--only", action="append", default=[], help="render just this mode")
    parser.add_argument(
        "--width",
        type=int,
        default=WIDTH,
        help=f"width of the WebM files (default {WIDTH}; 1920 for 1080p renders)",
    )
    parser.add_argument("--source", type=Path, help="your own main clip (default: generated)")
    parser.add_argument("--partner", type=Path, help="your own partner clip (default: generated)")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    own_clip = pick_clip(args.source, args.out / "source" / "a.mp4")
    own_partner = pick_clip(args.partner, args.out / "source" / "b.mp4")
    have_ffedit = tools.find_tool("ffedit") is not None
    rendered: list[Mode] = []
    failed: list[str] = []
    with tempfile.TemporaryDirectory(prefix="moshpit-gallery-") as tmp:
        work = Path(tmp)
        clip = own_clip or make_clip(work / "a.mp4", CLIP_A, "0", args.width)
        partner = own_partner or make_clip(work / "b.mp4", CLIP_B, "2", args.width)
        to_webm(clip, args.out / "original.webm", args.width)
        for mode in all_modes():
            if args.only and mode.name not in args.only:
                continue
            if (
                mode.category in ("vector", "transfer")
                and mode.name != "flow_warp"
                and not have_ffedit
            ):
                print(f"skipped {mode.name}: ffedit not found (moshpit-menagerie doctor)")
                continue
            try:
                render_mode(mode, clip, partner, work, args.out, args.width)
            except (RunnerError, OSError, ValueError) as exc:
                failed.append(mode.name)
                print(f"FAILED {mode.name}: {str(exc).splitlines()[0]}", file=sys.stderr)
                continue
            rendered.append(mode)
            print(f"rendered {mode.name}")
    (args.out / "index.md").write_text(index_page(rendered), encoding="utf-8")
    print(f"{len(rendered)} mode(s) in {args.out}; {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
