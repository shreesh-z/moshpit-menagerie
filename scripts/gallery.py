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

from moshpit_menagerie.core import tools
from moshpit_menagerie.core.gallery import (
    CLIP_A,
    CLIP_B,
    WIDTH,
    make_clip,
    needs_ffedit,
    render_mode,
    to_webm,
)
from moshpit_menagerie.core.runner import RunnerError
from moshpit_menagerie.modes.base import Mode, all_modes


def pick_clip(explicit: Path | None, default: Path) -> Path | None:
    """The explicit path (must exist), else ``default`` if it exists, else None (generate)."""
    if explicit is not None:
        if not explicit.is_file():
            raise SystemExit(f"clip not found: {explicit}")
        return explicit
    return default if default.is_file() else None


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
            if needs_ffedit(mode) and not have_ffedit:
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
