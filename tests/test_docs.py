"""The generated mode pages, the docs build, and the packaging files."""

from __future__ import annotations

import configparser
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

from moshpit_menagerie.modes.base import all_modes, param_specs

ROOT = Path(__file__).resolve().parents[1]


def load_script(name: str):  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_split_docstring_turns_sections_into_text() -> None:
    gen = load_script("gen_mode_docs")
    doc = (
        "melt: remove things.\n\nWhat it looks like\n    It melts.\n    Slowly.\n\n"
        "Why it happens\n    Codec."
    )
    summary, sections = gen.split_docstring(doc)
    assert summary == "Remove things."
    assert sections == {"What it looks like": "It melts.\nSlowly.", "Why it happens": "Codec."}


def test_every_mode_gets_a_page_with_all_its_parameters(tmp_path: Path) -> None:
    gen = load_script("gen_mode_docs")
    written = gen.write_mode_docs(tmp_path / "modes")
    assert len(written) == len(all_modes()) + 1  # one per mode and the index
    assert gen.write_mode_docs(tmp_path / "modes") == []  # unchanged pages are not rewritten
    for mode in all_modes():
        page = (tmp_path / "modes" / f"{mode.name}.md").read_text(encoding="utf-8")
        assert page.startswith(f"# {mode.name}") and "## What it looks like" in page
        assert "## Why it happens" in page
        for spec in param_specs(mode.Params):
            assert f"`{spec.name}`" in page, (mode.name, spec.name)


def test_gallery_clip_is_embedded_only_when_it_exists(tmp_path: Path) -> None:
    gen = load_script("gen_mode_docs")
    gallery = tmp_path / "gallery"
    gallery.mkdir()
    mode = all_modes()[0]
    assert "<video" not in gen.mode_doc(mode, gallery)
    (gallery / f"{mode.name}.webm").write_bytes(b"x")
    assert f"../gallery/{mode.name}.webm" in gen.mode_doc(mode, gallery)


def test_the_site_builds_without_warnings(tmp_path: Path) -> None:
    if importlib.util.find_spec("material") is None:
        pytest.skip("mkdocs-material is not installed (the `dev` extra)")
    env = os.environ | {"NO_MKDOCS_2_WARNING": "1"}
    result = subprocess.run(
        [sys.executable, "-m", "mkdocs", "build", "--strict", "-q", "-d", str(tmp_path / "site")],
        cwd=ROOT, capture_output=True, text=True, env=env,
    )  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "site" / "modes" / "vortex" / "index.html").is_file()


def test_desktop_entry_launches_the_gui_entry_point() -> None:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(ROOT / "packaging" / "moshpit-menagerie.desktop", encoding="utf-8")
    entry = parser["Desktop Entry"]
    assert entry["Name"] == "Moshpit Menagerie" and entry["Exec"].startswith(
        "moshpit-menagerie-gui"
    )
    assert (ROOT / "packaging" / f"{entry['Icon']}.svg").is_file()
    assert "moshpit-menagerie-gui" in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_pkgbuild_never_bundles_ffglitch() -> None:
    text = (ROOT / "packaging" / "PKGBUILD").read_text(encoding="utf-8")
    assert "GPL-3.0-or-later" in text and "ffglitch" in text
    assert "ffglitch'" not in text.split("depends=(")[1].split(")")[0]  # not a dependency
