"""Render the GUI offscreen to PNGs so layout problems can be seen without a display.

Usage: ``python scripts/gui_snapshots.py [--out gui_snapshots] [--themes calm]
[--sizes 1280x720 ...] [--scales 1 1.25 1.5]``.  Output goes to a git-ignored folder; never
commit it.  Scenes: the empty window, a loaded clip with three steps (one with regions) and
finished/failed/running jobs, Settings, the exit dialog and the Mutate view.  Real mpv cannot
be shown offscreen (the video area is the placeholder), and the config/cache dirs are isolated
so nothing of the user's is touched.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["MOSHPIT_MENAGERIE_NO_MPV"] = "1"

SIZES = ("1280x720", "1536x960", "1920x1080")


def make_clip(path: Path) -> None:
    """A small textured clip (testsrc2 is flat enough, but fine for layout checks)."""
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=480x272:rate=25",
         "-t", "4", "-an", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )  # fmt: skip


def run(args: argparse.Namespace) -> int:
    work = Path(tempfile.mkdtemp(prefix="moshpit-snap-"))
    os.environ["XDG_CONFIG_HOME"] = str(work / "config")
    os.environ["XDG_CACHE_HOME"] = str(work / "cache")
    os.environ["QT_SCALE_FACTOR"] = args.scale
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from moshpit_menagerie.core import config as cfg
    from moshpit_menagerie.gui.app import MainWindow
    from moshpit_menagerie.gui.cache_exit import ExitAnswer, ExitPrompts, ExitQuestion
    from moshpit_menagerie.gui.jobs import JobContext
    from moshpit_menagerie.gui.theme import Prefs

    class QuietPrompts(ExitPrompts):
        def confirm_exit(self, parent, question):  # type: ignore[no-untyped-def]
            return ExitAnswer(clear=None)

    app = QApplication.instance() or QApplication(sys.argv)

    def pump(ms: int) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def wait_for(cond, seconds: float = 60.0) -> None:  # type: ignore[no-untyped-def]
        waited = 0.0
        while not cond() and waited < seconds:
            pump(100)
            waited += 0.1

    out = Path(args.out) / f"scale{args.scale}"
    out.mkdir(parents=True, exist_ok=True)
    cfg.set_value("gpu_backend", "cpu")
    clip = work / "clip.mp4"
    make_clip(clip)

    def scene(theme_name: str, size: str, prefs: Prefs) -> None:
        w, h = (int(v) for v in size.split("x"))
        tag = f"{theme_name}_{size}"
        window = MainWindow(prefs)
        window.resize(w, h)
        window.show()
        pump(300)
        window.grab().save(str(out / f"{tag}_empty.png"))

        window.open_file(clip)
        wait_for(lambda: window.plain_video is not None)
        window.add_step("bloom")
        window.add_step("stutter")
        window.add_step("melt")
        window.on_timeline_regions([(0.5, 1.5), (2.5, 3.2)])
        wait_for(lambda: window.preview_result is not None)

        gate = threading.Event()
        window.jobs.submit("Render full: bloom", lambda ctx: 1, kind="render")

        def boom(ctx: JobContext) -> None:
            raise RuntimeError("ffmpeg exited with code 183\nstderr tail: No such device")

        window.jobs.submit("Render full: melt", boom, kind="render")
        window.jobs.submit("Render full: stutter", lambda ctx: gate.wait(20), kind="render")
        pump(600)
        window.grab().save(str(out / f"{tag}_main.png"))
        gate.set()

        window.picker.open_chooser()  # the Add step popup
        pump(200)
        window.picker.chooser.grab().save(str(out / f"{tag}_chooser.png"))
        window.picker.chooser.hide()

        window.show_settings()
        pump(300)
        window.settings.resize(min(w, 760), min(h, 780))
        for page in ("Appearance", "ffglitch", "GPU", "Cache"):
            window.settings.show_page(page)
            if page == "ffglitch":  # a very long path: it must be elided, not widen the page
                window.settings.ffglitch.setText("/very/long/folder/name/" * 8 + "ffglitch")
            pump(150)
            window.settings.grab().save(str(out / f"{tag}_settings_{page}.png"))
        window.settings.close()

        def snap_dialog() -> None:
            box = app.activeModalWidget()
            if box is not None:
                box.grab().save(str(out / f"{tag}_exit.png"))
                box.close()

        QTimer.singleShot(400, snap_dialog)
        ExitPrompts().confirm_exit(
            window, ExitQuestion(1, ("2 previews", "1 render"), "812.4 MB", "5", "ask")
        )

        window.open_mutate()
        pump(200)
        wait_for(lambda: not window.jobs.active("mutant"), 60.0)
        if window.mutate_view is not None:
            window.mutate_view.resize(min(w, 1280), min(h, 760))
            window.mutate_view.grab().save(str(out / f"{tag}_mutate.png"))
            window.mutate_view.close()

        window.jobs.cancel_all()
        window.jobs.wait(15000)
        window.exit_prompts = QuietPrompts()  # closing after work would open a modal and hang
        window.close()

    for theme_name in args.themes:
        prefs = Prefs()
        prefs.set_theme(theme_name, save=False)
        for size in args.sizes:
            scene(theme_name, size, prefs)
    print(f"wrote PNGs under {out}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="gui_snapshots")
    parser.add_argument("--themes", nargs="+", default=["calm"])
    parser.add_argument("--sizes", nargs="+", default=list(SIZES))
    parser.add_argument("--scale", default="1", help="QT_SCALE_FACTOR (1, 1.25, 1.5)")
    return run(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
