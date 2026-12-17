"""Renders the example videos in the background, one mode at a time.

The welcome window plays the files from ``core.gallery.gallery_dir()``.  :class:`GallerySeeder`
fills that folder through the normal job queue (kind ``gallery``, hidden from the Jobs list
like the other background kinds) and tells the window as each file becomes ready, so the
tutorial is usable while the rest is still rendering.  Files that are already current are
reused, so later sessions finish at once.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from moshpit_menagerie.core import gallery
from moshpit_menagerie.gui.jobs import Job, JobContext, JobManager, JobState
from moshpit_menagerie.gui.naming import tutorial_order
from moshpit_menagerie.modes.base import Mode

log = logging.getLogger("moshpit_menagerie.gui.gallery_seed")


class GallerySeeder(QObject):
    """Starts one seeding job per session and relays its progress as Qt signals."""

    ready = Signal(str)  # an example's name: its video can be played now
    failed = Signal(str, str)  # name, first line of the error
    progress = Signal(int, int)  # examples looked at, total
    finished = Signal()

    def __init__(
        self,
        jobs: JobManager,
        dest: Path | None = None,
        clips: tuple[Path, Path] | None = None,
    ) -> None:
        super().__init__()
        self.jobs = jobs
        self.dest = dest or gallery.gallery_dir()
        self.clips = clips or gallery.bundled_clips()
        self.modes: list[Mode] = tutorial_order(gallery.example_modes())
        self.job: Job | None = None
        self.result: gallery.SeedResult | None = None

    @property
    def running(self) -> bool:
        return self.job is not None and not self.job.state.finished

    def start(self) -> bool:
        """Begin seeding unless it is running or the sample clips are missing; True if started."""
        if self.running or self.result is not None:
            return False
        if self.clips is None:
            log.warning("The sample clips are not installed; the examples cannot be rendered.")
            self.finished.emit()
            return False
        self.job = self.jobs.submit(
            "Render example videos", self._work, kind="gallery", on_done=self._done
        )
        return True

    def _work(self, ctx: JobContext) -> gallery.SeedResult:
        assert self.clips is not None
        clip, partner = self.clips

        def progress(done: int, total: int) -> None:
            ctx.set_progress(int(100 * done / total), f"example {min(done + 1, total)} of {total}")
            self.progress.emit(done, total)

        # Signals are emitted from this worker thread; Qt queues them to the GUI thread.
        return gallery.seed_gallery(
            self.dest,
            clip,
            partner,
            self.modes,
            cancel=ctx.cancel,
            on_ready=self.ready.emit,
            on_failed=self.failed.emit,
            on_progress=progress,
        )

    def _done(self, job: Job) -> None:
        if job.state is JobState.DONE:
            self.result = job.result
        elif job.state is JobState.FAILED:
            log.warning("The example videos could not be rendered: %s", job.error)
        self.finished.emit()
