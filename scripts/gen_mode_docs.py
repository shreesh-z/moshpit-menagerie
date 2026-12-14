"""Write one Markdown page per mode, built from the mode's module docstring and its parameters.

Every mode file opens with "What it looks like / Why it happens / Parameters"; this script turns
those sections into headings and replaces the free-text parameter list by a table generated from
the declared ranges, so the pages cannot drift from the code.

Run by hand with ``python scripts/gen_mode_docs.py docs/modes`` or let mkdocs do it
(``scripts/mkdocs_hooks.py``).  The output directory is generated and git-ignored.
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

from moshpit_menagerie.modes.base import Mode, all_modes, param_specs

CATEGORY_BLURB = {
    "classic": "Bitstream edits: frames of the MPEG-4 stream are removed, repeated or swapped. "
    "No ffglitch needed.",
    "vector": "Motion-vector edits through ffedit: the vectors of every macroblock are "
    "rewritten by a numpy function. Needs ffglitch.",
    "transfer": "Motion borrowed from another clip (codec vectors, optical flow, or a warp). "
    "These modes need a partner clip.",
}
SECTIONS = ("What it looks like", "Why it happens")


def mode_doc(mode: Mode, gallery: Path | None = None) -> str:
    """The Markdown page of one mode (with its gallery clip when ``gallery`` has one)."""
    module = sys.modules[type(mode).__module__]
    summary, sections = split_docstring(module.__doc__ or "")
    lines = [f"# {mode.name}", "", f"*{mode.category} mode.* {summary}", ""]
    if gallery is not None and (gallery / f"{mode.name}.webm").is_file():
        video = f'<video src="../gallery/{mode.name}.webm" autoplay loop muted playsinline></video>'
        lines += [video, ""]
    for title in SECTIONS:
        if title in sections:
            lines += [f"## {title}", "", sections[title], ""]
    lines += ["## Parameters", "", parameter_table(mode), ""]
    lines += [
        "## Try it",
        "",
        "```",
        f"moshpit-menagerie run {mode.name} in.mp4 -o out.mp4 --seed 1 --region 2:5",
        "```",
        "",
    ]
    return "\n".join(lines)


def split_docstring(doc: str) -> tuple[str, dict[str, str]]:
    """``"name: summary\\n\\nTitle\\n    body..."`` -> (summary, {title: dedented body})."""
    first, _, rest = doc.strip().partition("\n")
    summary = first.split(":", 1)[-1].strip()
    summary = summary[:1].upper() + summary[1:]
    sections: dict[str, str] = {}
    title: str | None = None
    body: list[str] = []
    for line in rest.splitlines():
        if line and not line.startswith((" ", "\t")):  # an unindented line starts a section
            if title is not None:
                sections[title] = textwrap.dedent("\n".join(body)).strip()
            title, body = line.strip(), []
        else:
            body.append(line)
    if title is not None:
        sections[title] = textwrap.dedent("\n".join(body)).strip()
    return summary, sections


def parameter_table(mode: Mode) -> str:
    """Markdown table of the mode's parameters (``regions`` is common to all modes)."""
    rows = ["| Parameter | Default | Range / choices | Meaning |", "|---|---|---|---|"]
    for spec in param_specs(mode.Params):
        if spec.name == "regions":
            continue
        limits = f"{spec.range.lo} .. {spec.range.hi}" if spec.range else ""
        limits = ", ".join(spec.choices) if spec.choices else limits
        default = f"`{spec.default}`" if spec.default not in ("", None) else ""
        rows.append(f"| `{spec.name}` | {default} | {limits} | {spec.doc} |")
    rows.append(
        "| `regions` | whole clip | seconds | Time ranges the mode affects "
        "(`--region START:END`, repeatable). |"
    )
    return "\n".join(rows)


def index_doc() -> str:
    """The overview page: modes grouped by category."""
    lines = [
        "# Modes",
        "",
        "Every mode accepts `--region START:END` (seconds, repeatable) and a seed. "
        "`moshpit-menagerie modes` prints the same tables in the terminal.",
        "",
    ]
    by_category: dict[str, list[Mode]] = {}
    for mode in all_modes():
        by_category.setdefault(mode.category, []).append(mode)
    for category, modes in by_category.items():
        lines += [f"## {category.capitalize()}", "", CATEGORY_BLURB.get(category, ""), ""]
        for mode in modes:
            summary, _ = split_docstring(sys.modules[type(mode).__module__].__doc__ or "")
            lines.append(f"- [`{mode.name}`]({mode.name}.md): {summary}")
        lines.append("")
    return "\n".join(lines)


def write_mode_docs(dest: Path) -> list[Path]:
    """Write the index and every mode page into ``dest``; only changed files are rewritten."""
    dest.mkdir(parents=True, exist_ok=True)
    gallery = dest.parent / "gallery"  # optional: made by scripts/gallery.py
    pages = {"index.md": index_doc()} | {f"{m.name}.md": mode_doc(m, gallery) for m in all_modes()}
    written = []
    for name, text in pages.items():
        path = dest / name
        if not path.exists() or path.read_text(encoding="utf-8") != text:  # keeps `serve` calm
            path.write_text(text, encoding="utf-8")
            written.append(path)
    return written


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/modes")
    print(f"{len(write_mode_docs(target))} page(s) written to {target}")
