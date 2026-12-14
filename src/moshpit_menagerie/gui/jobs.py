"""Background jobs: a bounded ``QThreadPool``, progress, cancellation, and the queue widget.

The GUI thread never does real work.  Everything slow (normalizing, previews, renders,
thumbnails) is a :class:`Job` whose function receives a :class:`JobContext`; it reports ffmpeg
progress through ``ctx.on_progress`` and checks ``ctx.cancel``.  Results and errors come back
on the GUI thread through :class:`JobManager` signals, so nothing blocks and no modal dialog is
needed: failures show in the status line and in the queue row.
"""

from __future__ import annotations

import itertools
import logging
import os
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from moshpit_menagerie.core.runner import Cancelled

log = logging.getLogger("moshpit_menagerie.gui.jobs")


def default_thread_count() -> int:
    """Pool size: ``min(cores // 2, 4)`` (ffmpeg is multithreaded itself), at least 2."""
    return max(2, min((os.cpu_count() or 2) // 2, 4))


class JobState(Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def finished(self) -> bool:
        return self in (JobState.DONE, JobState.FAILED, JobState.CANCELLED)


class JobContext:
    """What a job function gets: a progress callback and a cancel event."""

    def __init__(self, job: Job, report: Callable[[Job], None]) -> None:
        self.job = job
        self.cancel = job.cancel
        self._report = report

    def on_progress(self, block: dict[str, str]) -> None:
        """ffmpeg ``-progress`` callback: ``frame=N`` becomes a percentage if the total is known."""
        frame = block.get("frame", "")
        if not frame.strip().isdigit():
            return
        done = int(frame)
        total = self.job.expected_frames
        self.job.percent = min(99, int(100 * done / total)) if total else None
        self.job.message = f"frame {done}" + (f" of ~{total}" if total else "")
        self._report(self.job)


@dataclass
class Job:
    """One unit of background work and everything the queue shows about it."""

    id: int
    title: str
    kind: str
    fn: Callable[[JobContext], Any]
    expected_frames: int | None = None
    output_dir: Path | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    state: JobState = JobState.QUEUED
    percent: int | None = None
    message: str = ""
    result: Any = None
    error: str = ""


class _Signals(QObject):
    changed = Signal(object)  # Job: state or progress changed


class _Runnable(QRunnable):
    def __init__(self, job: Job, signals: _Signals) -> None:
        super().__init__()
        self.job, self.signals = job, signals

    def run(self) -> None:
        job = self.job
        if job.cancel.is_set():  # cancelled while still queued
            job.state = JobState.CANCELLED
            self._emit(job)
            return
        job.state = JobState.RUNNING
        self._emit(job)
        ctx = JobContext(job, self._emit)
        try:
            job.result = job.fn(ctx)
            job.state = JobState.CANCELLED if job.cancel.is_set() else JobState.DONE
            job.percent = 100 if job.state is JobState.DONE else job.percent
        except Cancelled:
            job.state = JobState.CANCELLED
        except Exception as exc:  # noqa: BLE001 - every failure must reach the user, never kill the pool
            log.debug("job %s failed:\n%s", job.title, traceback.format_exc())
            job.state, job.error = JobState.FAILED, str(exc)
        self._emit(job)

    def _emit(self, job: Job) -> None:
        try:
            self.signals.changed.emit(job)
        except (
            RuntimeError
        ):  # the manager was destroyed while we ran (window closed): nobody to tell
            log.debug("job %s finished after shutdown", job.title)


class JobManager(QObject):
    """Owns the thread pool and the list of jobs."""

    jobAdded = Signal(object)
    jobChanged = Signal(object)

    def __init__(self, threads: int | None = None) -> None:
        super().__init__()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(threads or default_thread_count())
        self.jobs: list[Job] = []
        self._ids = itertools.count(1)
        self._done_callbacks: dict[int, Callable[[Job], None]] = {}
        self._closed = False
        self._signals = _Signals()
        self._signals.changed.connect(self._on_changed, Qt.ConnectionType.QueuedConnection)

    def submit(
        self,
        title: str,
        fn: Callable[[JobContext], Any],
        *,
        kind: str = "task",
        expected_frames: int | None = None,
        output_dir: Path | None = None,
        on_done: Callable[[Job], None] | None = None,
        cancel_same_kind: bool = False,
    ) -> Job:
        """Queue ``fn``; ``on_done(job)`` runs on the GUI thread when it ends (any state).

        ``cancel_same_kind`` cancels earlier unfinished jobs of ``kind`` (latest wins: used for
        previews so a stale render never overwrites a newer one).
        """
        if cancel_same_kind:
            self.cancel_kind(kind)
        job = Job(next(self._ids), title, kind, fn, expected_frames, output_dir)
        self.jobs.append(job)
        if on_done is not None:
            self._done_callbacks[job.id] = on_done
        self.jobAdded.emit(job)
        self.pool.start(_Runnable(job, self._signals))
        return job

    def cancel(self, job: Job) -> None:
        """Ask a job to stop (running ffmpeg processes are terminated)."""
        job.cancel.set()
        if job.state is JobState.QUEUED:
            self.jobChanged.emit(job)

    def cancel_kind(self, kind: str) -> None:
        for job in self.jobs:
            if job.kind == kind and not job.state.finished:
                self.cancel(job)

    def cancel_all(self) -> None:
        for job in self.jobs:
            if not job.state.finished:
                self.cancel(job)

    def active(self, kind: str | None = None) -> list[Job]:
        return [j for j in self.jobs if not j.state.finished and (kind is None or j.kind == kind)]

    def shutdown(self, msecs: int = 8000) -> None:
        """Cancel everything, wait for the pool, and drop pending callbacks.

        Completion signals of jobs that were still running arrive on the GUI thread *after* the
        window may be gone; without this their ``on_done`` would touch deleted widgets.
        """
        self.cancel_all()
        self._closed = True
        self._done_callbacks.clear()
        self.pool.waitForDone(msecs)

    def wait(self, msecs: int = 30000) -> bool:
        """Block until the pool is idle (used when closing the window and in tests)."""
        return self.pool.waitForDone(msecs)

    @Slot(object)
    def _on_changed(self, job: Job) -> None:
        if self._closed:
            return  # shut down: nobody is listening any more
        self.jobChanged.emit(job)
        if job.state.finished and (callback := self._done_callbacks.pop(job.id, None)):
            callback(job)


COLUMNS = ("Job", "Progress", "Status", "")
PROGRESS_COL, STATUS_COL, BUTTON_COL = 1, 2, 3
BAR_HEIGHT = 24


class JobTable(QTableWidget):
    """The queue: a row per job with a progress bar, Cancel and Open-folder buttons."""

    def __init__(self, manager: JobManager, reduce_motion: Callable[[], bool]) -> None:
        super().__init__(0, len(COLUMNS))
        self.manager, self._reduce = manager, reduce_motion
        self._rows: dict[int, int] = {}
        self.setHorizontalHeaderLabels(list(COLUMNS))
        header = self.horizontalHeader()
        # Job, Progress and Status share all the width left over by the buttons, so the bar and
        # the text grow and shrink with the window.
        for column in (0, PROGRESS_COL, STATUS_COL):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(BUTTON_COL, QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(90)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(56)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        manager.jobAdded.connect(self._add)
        manager.jobChanged.connect(self._update)

    def _add(self, job: Job) -> None:
        row = self.rowCount()
        self.insertRow(row)
        self._rows[job.id] = row
        title = QTableWidgetItem(job.title)
        title.setToolTip(job.title)
        self.setItem(row, 0, title)
        self.setItem(row, STATUS_COL, QTableWidgetItem())
        self.setCellWidget(row, PROGRESS_COL, self._progress_cell())
        self.setCellWidget(row, BUTTON_COL, self._buttons(job))
        self.scrollToBottom()
        self._update(job)

    @staticmethod
    def _progress_cell() -> QWidget:
        """A bar of fixed height, centred in the row (a bare cell widget would fill all of it)."""
        cell = QWidget()
        cell.setObjectName("jobCell")  # transparent, so the row colour shows through
        layout = QHBoxLayout(cell)
        layout.setContentsMargins(6, 0, 6, 0)
        bar = QProgressBar()
        bar.setFixedHeight(BAR_HEIGHT)
        bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addWidget(bar, 1, Qt.AlignmentFlag.AlignVCenter)
        cell.setProperty("bar", bar)
        return cell

    def progress_bar(self, row: int) -> QProgressBar:
        """The progress bar of ``row``."""
        cell = self.cellWidget(row, PROGRESS_COL)
        assert cell is not None
        bar = cell.property("bar")
        assert isinstance(bar, QProgressBar)
        return bar

    def status_text(self, row: int) -> str:
        """The status text of ``row`` (what the bar used to carry as its format)."""
        item = self.item(row, STATUS_COL)
        return item.text() if item else ""

    def _buttons(self, job: Job) -> QWidget:
        box = QWidget()
        box.setObjectName("jobCell")
        layout = QHBoxLayout(box)
        layout.setContentsMargins(2, 2, 2, 2)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("danger")
        cancel.clicked.connect(lambda: self.manager.cancel(job))
        folder = QPushButton("Open folder")
        folder.setVisible(False)
        folder.clicked.connect(lambda: self._open_folder(job))
        layout.addWidget(cancel)
        layout.addWidget(folder)
        box.setProperty("cancel", cancel)
        box.setProperty("folder", folder)
        return box

    @staticmethod
    def _open_folder(job: Job) -> None:
        if job.output_dir is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(job.output_dir)))

    def _update(self, job: Job) -> None:
        row = self._rows.get(job.id)
        if row is None:
            return
        bar = self.progress_bar(row)
        state = job.state
        first_error_line = job.error.splitlines()[0] if job.error else ""
        text = {
            JobState.QUEUED: "queued",
            JobState.CANCELLED: "cancelled",
            JobState.DONE: "done",
            JobState.FAILED: f"failed: {first_error_line}",
            JobState.RUNNING: job.message or "working...",
        }[state]
        if state is JobState.RUNNING and job.percent is None and not self._reduce():
            bar.setRange(0, 0)  # animated "busy" bar
            bar.setTextVisible(False)
        else:
            bar.setRange(0, 100)
            bar.setValue(job.percent or (100 if state is JobState.DONE else 0))
            bar.setTextVisible(job.percent is not None or state is JobState.DONE)
        bar.setToolTip(job.error or text)
        status = self.item(row, STATUS_COL)
        if status is not None:
            status.setText(text)
            status.setToolTip(job.error or text)
        buttons = self.cellWidget(row, BUTTON_COL)
        assert buttons is not None
        cancel, folder = buttons.property("cancel"), buttons.property("folder")
        cancel.setVisible(not state.finished)
        folder.setVisible(state is JobState.DONE and job.output_dir is not None)
