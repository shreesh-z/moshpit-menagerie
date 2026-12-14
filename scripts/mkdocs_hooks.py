"""mkdocs hooks: generate the per-mode pages before every build and put them in the nav."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))  # so `gen_mode_docs` imports from `scripts/`

from gen_mode_docs import write_mode_docs  # noqa: E402

from moshpit_menagerie.modes.base import all_modes  # noqa: E402


def on_config(config: Any) -> Any:
    """Add ``Modes`` (index + one page per mode, by category) to the navigation."""
    nav = [{"Overview": "modes/index.md"}]
    categories: dict[str, list[dict[str, str]]] = {}
    for mode in all_modes():
        categories.setdefault(mode.category.capitalize(), []).append(
            {mode.name: f"modes/{mode.name}.md"}
        )
    nav += [{name: pages} for name, pages in categories.items()]
    config["nav"] = [{"Modes": nav} if entry == "@modes" else entry for entry in config["nav"]]
    if (Path(config["docs_dir"]) / "gallery" / "index.md").is_file():  # made by scripts/gallery.py
        config["nav"].insert(-1, {"Gallery": "gallery/index.md"})
    return config


def on_pre_build(config: Any) -> None:
    write_mode_docs(Path(config["docs_dir"]) / "modes")
