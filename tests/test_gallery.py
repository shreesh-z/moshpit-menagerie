"""core.gallery: the example renders shared by the docs gallery and the welcome window."""

from __future__ import annotations

import json
import shutil
import threading
from pathlib import Path

import pytest

from moshpit_menagerie.core import gallery, tools
from moshpit_menagerie.modes.base import all_modes


@pytest.fixture
def clips(tmp_path: Path) -> tuple[Path, Path]:
    """Private copies of the sample clips (tests change their bytes)."""
    bundled = gallery.bundled_clips()
    assert bundled is not None, "the sample clips must ship inside the package"
    clip, partner = tmp_path / "a.mp4", tmp_path / "b.mp4"
    shutil.copy(bundled[0], clip)
    shutil.copy(bundled[1], partner)
    return clip, partner


@pytest.fixture
def fake_render(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the real renders by tiny files; returns the names rendered, in order."""
    rendered: list[str] = []

    def mode(mode, clip, partner, work, out, width=gallery.WIDTH, cancel=None):  # type: ignore[no-untyped-def]
        rendered.append(mode.name)
        gallery.video_path(out, mode.name).write_bytes(b"x")

    def original(clip, out, width=gallery.WIDTH, cancel=None):  # type: ignore[no-untyped-def]
        rendered.append(gallery.ORIGINAL)
        gallery.video_path(out, gallery.ORIGINAL).write_bytes(b"x")

    monkeypatch.setattr(gallery, "render_mode", mode)
    monkeypatch.setattr(gallery, "render_original", original)
    return rendered


def classic(*names: str) -> list:  # type: ignore[type-arg]
    return [m for m in all_modes() if m.name in names]


def test_gallery_dir_follows_xdg_data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    assert gallery.gallery_dir() == tmp_path / "share" / "moshpit-menagerie" / "gallery"


def test_example_modes_are_grouped_and_exclude_randomizers() -> None:
    modes = gallery.example_modes()
    categories = [m.category for m in modes]
    assert set(categories) == set(gallery.CATEGORY_ORDER)
    assert categories == sorted(categories, key=gallery.CATEGORY_ORDER.index)
    assert len(modes) == len({m.name for m in modes})


def test_only_vector_and_transfer_modes_need_ffedit() -> None:
    needing = {m.name for m in gallery.example_modes() if gallery.needs_ffedit(m)}
    assert "vortex" in needing and "transfer" in needing
    assert "bloom" not in needing and "flow_warp" not in needing


def test_example_key_tracks_every_input() -> None:
    mode = classic("bloom")[0]
    base = gallery.example_key("bloom", mode, "c1", "p1", 512, "ffmpeg 7")
    assert base == gallery.example_key("bloom", mode, "c1", "p1", 512, "ffmpeg 7")
    for changed in (("c2", "p1", 512, "ffmpeg 7"), ("c1", "p1", 320, "ffmpeg 7"),
                    ("c1", "p1", 512, "ffmpeg 8")):  # fmt: skip
        assert gallery.example_key("bloom", mode, *changed) != base


def test_partner_content_only_matters_to_modes_that_use_it() -> None:
    plain, mixing = classic("bloom")[0], classic("cross_mosh")[0]
    key = gallery.example_key
    assert key("bloom", plain, "c", "p1", 512, "f") == key("bloom", plain, "c", "p2", 512, "f")
    assert key("cross_mosh", mixing, "c", "p1", 512, "f") != key(
        "cross_mosh", mixing, "c", "p2", 512, "f"
    )


def test_seeding_renders_everything_then_reuses_it(
    tmp_path: Path, clips: tuple[Path, Path], fake_render: list[str]
) -> None:
    dest, modes = tmp_path / "out", classic("bloom", "melt")
    ready: list[str] = []
    first = gallery.seed_gallery(dest, *clips, modes, on_ready=ready.append)
    assert first.rendered == ["original", "bloom", "melt"] and not first.reused
    assert ready == ["original", "bloom", "melt"]
    fake_render.clear()
    again: list[str] = []
    second = gallery.seed_gallery(dest, *clips, modes, on_ready=again.append)
    assert not fake_render and second.reused == ["original", "bloom", "melt"]
    assert again == ["original", "bloom", "melt"]  # reused files are announced too


def test_changed_clip_or_missing_file_is_rendered_again(
    tmp_path: Path, clips: tuple[Path, Path], fake_render: list[str]
) -> None:
    dest, modes = tmp_path / "out", classic("bloom", "melt")
    gallery.seed_gallery(dest, *clips, modes)
    fake_render.clear()
    gallery.video_path(dest, "melt").unlink()
    gallery.seed_gallery(dest, *clips, modes)
    assert fake_render == ["melt"]
    fake_render.clear()
    clips[0].write_bytes(clips[0].read_bytes() + b"\0")  # clip A changed: everything is stale
    gallery.seed_gallery(dest, *clips, modes)
    assert fake_render == ["original", "bloom", "melt"]


def test_a_damaged_manifest_means_render_again(
    tmp_path: Path, clips: tuple[Path, Path], fake_render: list[str]
) -> None:
    dest, modes = tmp_path / "out", classic("bloom")
    gallery.seed_gallery(dest, *clips, modes)
    (dest / gallery.MANIFEST).write_text("{not json", encoding="utf-8")
    fake_render.clear()
    gallery.seed_gallery(dest, *clips, modes)
    assert fake_render == ["original", "bloom"]
    entries = json.loads((dest / gallery.MANIFEST).read_text(encoding="utf-8"))["entries"]
    assert set(entries) == {"original", "bloom"}


def test_one_failing_mode_does_not_stop_the_others(
    tmp_path: Path, clips: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,
    fake_render: list[str],
) -> None:  # fmt: skip
    real = gallery.render_mode

    def flaky(mode, *args, **kwargs):  # type: ignore[no-untyped-def]
        if mode.name == "bloom":
            raise ValueError("ffmpeg exploded\nsecond line")
        real(mode, *args, **kwargs)

    monkeypatch.setattr(gallery, "render_mode", flaky)
    failed: list[tuple[str, str]] = []
    result = gallery.seed_gallery(
        tmp_path / "out", *clips, classic("bloom", "melt"),
        on_failed=lambda n, m: failed.append((n, m)),
    )  # fmt: skip
    assert result.failed == {"bloom": "ffmpeg exploded"} and failed == [
        ("bloom", "ffmpeg exploded")
    ]
    assert "melt" in result.rendered
    entries = json.loads((tmp_path / "out" / gallery.MANIFEST).read_text(encoding="utf-8"))
    assert "bloom" not in entries["entries"]  # it will be tried again next time


def test_vector_modes_are_unavailable_without_ffedit(
    tmp_path: Path, clips: tuple[Path, Path], fake_render: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    real = tools.find_tool
    monkeypatch.setattr(
        gallery.tools, "find_tool", lambda n, *a: None if n == "ffedit" else real(n)
    )
    modes = classic("bloom", "vortex")
    result = gallery.seed_gallery(tmp_path / "out", *clips, modes)
    assert result.unavailable == ["vortex"] and "vortex" not in fake_render


def test_cancel_stops_before_the_next_example(
    tmp_path: Path, clips: tuple[Path, Path], fake_render: list[str]
) -> None:
    cancel = threading.Event()
    seen: list[str] = []

    def stop_after_first(name: str) -> None:
        seen.append(name)
        cancel.set()

    result = gallery.seed_gallery(
        tmp_path / "out", *clips, classic("bloom", "melt"), cancel=cancel, on_ready=stop_after_first
    )
    assert result.cancelled and seen == ["original"] and fake_render == ["original"]


def test_a_real_render_writes_a_webm_and_no_partial_file(
    tmp_path: Path, clips: tuple[Path, Path]
) -> None:
    result = gallery.seed_gallery(tmp_path / "out", *clips, classic("bloom"), width=256)
    assert not result.failed, result.failed
    out = tmp_path / "out"
    assert gallery.video_path(out, "bloom").stat().st_size > 0
    assert gallery.video_path(out, gallery.ORIGINAL).stat().st_size > 0
    assert not list(out.glob(".*.part.webm"))


def test_cross_mosh_example_starts_after_a_few_seconds_of_clip_a() -> None:
    mode = classic("cross_mosh")[0]
    params = gallery.params_for(mode, Path("b.mp4"))
    regions = mode.Params.from_dict(params).regions  # type: ignore[attr-defined]
    start = regions[0][0]
    assert 2.0 <= start <= 4.0  # A plays unchanged before B's motion takes over
    for name in ("splice_swap", "transfer", "flow_transfer", "flow_warp"):
        assert "regions" not in gallery.SHOWCASE.get(name, {})
