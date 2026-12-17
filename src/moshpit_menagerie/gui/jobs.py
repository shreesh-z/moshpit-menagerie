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
import shlex
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRectF,
    QRunnable,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.core.runner import Cancelled, RunnerError
from moshpit_menagerie.gui.icons import set_icon
from moshpit_menagerie.gui.theme import active_palette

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

    def set_progress(self, percent: int | None, message: str) -> None:
        """Report progress that does not come from ffmpeg (for example "3 of 20 examples")."""
        self.job.percent = percent
        self.job.message = message
        self._report(self.job)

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
    command: str = ""  # the subprocess command line when a RunnerError ended the job
    started: float | None = None  # time.monotonic() when it began running
    finished: float | None = None  # ... and when it ended

    def elapsed(self, now: float | None = None) -> float | None:
        """Seconds since it started (running) or its total run time (finished)."""
        if self.started is None:
            return None
        end = self.finished if self.finished is not None else (now or time.monotonic())
        return max(end - self.started, 0.0)

    def eta(self, now: float | None = None) -> float | None:
        """Estimated seconds left, only while running with a known percentage."""
        spent = self.elapsed(now)
        if self.state is not JobState.RUNNING or spent is None or not self.percent:
            return None
        return spent * (100 - self.percent) / self.percent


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
            job.finished = time.monotonic()
            self._emit(job)
            return
        job.state = JobState.RUNNING
        job.started = time.monotonic()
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
            if isinstance(exc, RunnerError):
                job.command = shlex.join(exc.cmd)
        job.finished = time.monotonic()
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


BACKGROUND_KINDS = frozenset({"inspect", "gallery"})  # thumbnails, cache checks, example renders
COLUMNS = ("Job", "Progress", "Status", "Time", "")
PROGRESS_COL, STATUS_COL, TIME_COL, BUTTON_COL = 1, 2, 3, 4
BAR_HEIGHT = 16
ROW_HEIGHT = 34
# Compact widths (px): the queue lives under the media bin, so it must fit a narrow panel.
JOB_W, STATUS_W, TIME_W = 60, 68, 38
STATE_ROLE = Qt.ItemDataRole.UserRole


def format_duration(seconds: float | None) -> str:
    """``75`` -> ``1:15``; ``3700`` -> ``1:01:40``; ``None`` -> ``""``."""
    if seconds is None:
        return ""
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def time_text(job: Job, now: float | None = None) -> str:
    """Elapsed time, plus ``~0:30 left`` when the percentage is known."""
    spent = job.elapsed(now)
    if spent is None:
        return ""
    left = job.eta(now)
    text = format_duration(spent)
    return f"{text} · ~{format_duration(left)} left" if left is not None else text


def elapsed_text(job: Job, now: float | None = None) -> str:
    """Elapsed time only (the compact Time column); the ETA is in the cell's tooltip."""
    return format_duration(job.elapsed(now))


def state_message(job: Job) -> str:
    """The text next to the state chip: progress while running, the error line when failed."""
    if job.state is JobState.RUNNING:
        return job.message or "working..."
    if job.state is JobState.FAILED:
        return job.error.splitlines()[0] if job.error else "?"
    return ""


class StatusDelegate(QStyledItemDelegate):
    """A state chip (always a word, tinted by state) followed by the message."""

    def paint(  # noqa: N802 (Qt API)
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        pal = active_palette()
        state = str(index.data(STATE_ROLE) or "queued")
        colour = QColor(
            {
                "running": pal.accent_alt,
                "done": pal.ok,
                "failed": pal.danger,
            }.get(state, pal.text_muted)
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(option.font)
        font.setPointSizeF(max(font.pointSizeF() - 1, 7))
        font.setBold(True)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(state) + 12
        rect = QRectF(option.rect)
        chip = QRectF(rect.left() + 4, rect.center().y() - 9, width, 18)
        fill = QColor(colour)
        fill.setAlpha(38)
        painter.setBrush(fill)
        painter.setPen(QPen(colour, 1))
        painter.drawRoundedRect(chip, 9, 9)
        painter.setPen(colour)
        painter.drawText(chip, Qt.AlignmentFlag.AlignCenter, state)
        message = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        if message and rect.right() - chip.right() > 60:  # else it is in the tooltip
            plain = QFont(option.font)
            plain.setPointSizeF(max(plain.pointSizeF() - 1, 7))
            painter.setFont(plain)
            painter.setPen(QColor(pal.text_muted))
            left = chip.right() + 8
            text = painter.fontMetrics().elidedText(
                message, Qt.TextElideMode.ElideRight, int(rect.right() - left - 4)
            )
            painter.drawText(
                QRectF(left, rect.top(), rect.right() - left, rect.height()),
                Qt.AlignmentFlag.AlignVCenter,
                text,
            )
        painter.restore()


class JobDetails(QWidget):
    """A non-modal window with a job's full error and command (selectable, with Copy)."""

    def __init__(self, job: Job) -> None:
        super().__init__()
        self.setWindowTitle(f"Details: {job.title}")
        self.resize(760, 420)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        copy = QPushButton("Copy")
        close = QPushButton("Close")
        copy.clicked.connect(self.copy)
        close.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(copy)
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.text, 1)
        layout.addLayout(buttons)
        self.show_job(job)

    @staticmethod
    def describe(job: Job) -> str:
        """Everything worth pasting into a bug report: title, state, error, command."""
        parts = [f"Job: {job.title}", f"State: {job.state.value}"]
        if job.error:
            parts += ["", "Error:", job.error]
        if job.command:
            parts += ["", "Command:", job.command]
        return "\n".join(parts)

    def show_job(self, job: Job) -> None:
        self.text.setPlainText(self.describe(job))

    def copy(self) -> None:
        QGuiApplication.clipboard().setText(self.text.toPlainText())


class JobTable(QTableWidget):
    """The queue: a row per job with a progress bar, a state chip, time and buttons.

    Background ``inspect`` jobs are hidden unless :meth:`set_show_background`; finished
    previews are replaced by the newest one; :meth:`clear_finished` empties the table of
    everything that is done (the manager keeps its history for the exit prompt).
    """

    def __init__(self, manager: JobManager, reduce_motion: Callable[[], bool]) -> None:
        super().__init__(0, len(COLUMNS))
        self.manager, self._reduce = manager, reduce_motion
        self._items: dict[int, QTableWidgetItem] = {}  # job id -> its title cell
        self._jobs: dict[int, Job] = {}
        self._details: dict[int, JobDetails] = {}
        self._show_background = False
        self.setHorizontalHeaderLabels(list(COLUMNS))
        header = self.horizontalHeader()
        # The bar takes whatever the compact fixed columns leave over; the header row is hidden
        # (the columns explain themselves) to save a line of height.
        header.setSectionResizeMode(PROGRESS_COL, QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, JOB_W), (STATUS_COL, STATUS_W), (TIME_COL, TIME_W)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.setColumnWidth(column, width)
        header.setSectionResizeMode(BUTTON_COL, QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(False)
        header.setVisible(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header.setMinimumSectionSize(24)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        # Tab must not walk through cells: only a visible Cancel / Open folder button is a stop.
        self.setTabKeyNavigation(False)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setMinimumHeight(48)  # the panel may be dragged small; rows scroll
        self.setItemDelegateForColumn(STATUS_COL, StatusDelegate(self))
        self._clock = QTimer(self)  # refreshes elapsed times while something runs
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)
        manager.jobAdded.connect(self._add)
        manager.jobChanged.connect(self._update)

    # ------------------------------------------------------------------ rows

    def _row(self, job: Job) -> int | None:
        item = self._items.get(job.id)
        return None if item is None else self.row(item)

    def _add(self, job: Job) -> None:
        if job.kind == "preview":
            self._collapse_previews()
        row = self.rowCount()
        self.insertRow(row)
        title = QTableWidgetItem(job.title)
        title.setToolTip(job.title)
        self._items[job.id] = title
        self._jobs[job.id] = job
        self.setItem(row, 0, title)
        self.setItem(row, STATUS_COL, QTableWidgetItem())
        self.setItem(row, TIME_COL, QTableWidgetItem())
        self.setCellWidget(row, PROGRESS_COL, self._progress_cell())
        self.setCellWidget(row, BUTTON_COL, self._buttons(job))
        self.setRowHidden(row, job.kind in BACKGROUND_KINDS and not self._show_background)
        self.scrollToBottom()
        self._update(job)

    def _remove(self, job_id: int) -> None:
        item = self._items.pop(job_id, None)
        self._jobs.pop(job_id, None)
        window = self._details.pop(job_id, None)
        if window is not None:
            window.close()
        if item is not None:
            self.removeRow(self.row(item))

    def _collapse_previews(self) -> None:
        """A new preview replaces the finished ones (failures stay: they explain something)."""
        for job_id, job in list(self._jobs.items()):
            if job.kind == "preview" and job.state.finished and job.state is not JobState.FAILED:
                self._remove(job_id)

    def clear_finished(self) -> None:
        """Remove every finished job from the table (running and queued ones stay)."""
        for job_id, job in list(self._jobs.items()):
            if job.state.finished:
                self._remove(job_id)

    def set_show_background(self, show: bool) -> None:
        """Show or hide the background (``inspect``) jobs."""
        self._show_background = show
        for job in self._jobs.values():
            row = self._row(job)
            if row is not None:
                self.setRowHidden(row, job.kind in BACKGROUND_KINDS and not show)

    def visible_jobs(self) -> list[Job]:
        """The jobs whose rows are shown (for the tests and the status bar)."""
        shown = []
        for job in self._jobs.values():
            row = self._row(job)
            if row is not None and not self.isRowHidden(row):
                shown.append(job)
        return shown

    # -------------------------------------------------------------- row widgets

    @staticmethod
    def _progress_cell() -> QWidget:
        """A bar of fixed height, centred in the row (a bare cell widget would fill all of it)."""
        cell = QWidget()
        cell.setObjectName("jobCell")  # transparent, so the row colour shows through
        cell.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QHBoxLayout(cell)
        layout.setContentsMargins(6, 0, 6, 0)
        bar = QProgressBar()
        bar.setFixedHeight(BAR_HEIGHT)
        bar.setFocusPolicy(Qt.FocusPolicy.NoFocus)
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
        """The message next to the state chip of ``row`` (progress, or the error's first line)."""
        item = self.item(row, STATUS_COL)
        return item.text() if item else ""

    def state_text(self, row: int) -> str:
        """The state chip's word for ``row``: queued, running, done, failed or cancelled."""
        item = self.item(row, STATUS_COL)
        return str(item.data(STATE_ROLE)) if item else ""

    def _buttons(self, job: Job) -> QWidget:
        box = QWidget()
        box.setObjectName("jobCell")
        box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QHBoxLayout(box)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)
        cancel = self._icon_button("x", "Cancel this job", "danger")
        cancel.clicked.connect(lambda: self.manager.cancel(job))
        folder = self._icon_button("folder-open", "Open the output folder")
        folder.setVisible(False)
        folder.clicked.connect(lambda: self._open_folder(job))
        details = self._icon_button("info", "Show the error and the command")
        details.setVisible(False)
        details.clicked.connect(lambda: self.show_details(job))
        for button in (cancel, folder, details):
            layout.addWidget(button)
        box.setProperty("cancel", cancel)
        box.setProperty("folder", folder)
        box.setProperty("details", details)
        return box

    @staticmethod
    def _icon_button(icon_name: str, tip: str, name: str = "") -> QPushButton:
        """A small icon-only button for the row (the tooltip is also its accessible name)."""
        button = QPushButton()
        set_icon(button, icon_name)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.setFixedSize(26, 26)
        if name:
            button.setObjectName(name)
        return button

    @staticmethod
    def _open_folder(job: Job) -> None:
        if job.output_dir is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(job.output_dir)))

    def show_details(self, job: Job) -> JobDetails:
        """Open (or refresh and raise) the non-modal details window of ``job``."""
        window = self._details.get(job.id)
        if window is None:
            window = JobDetails(job)
            self._details[job.id] = window
        else:
            window.show_job(job)
        window.show()
        window.raise_()
        return window

    # ---------------------------------------------------------------- updating

    def _update(self, job: Job) -> None:
        row = self._row(job)
        if row is None:
            return
        bar = self.progress_bar(row)
        state = job.state
        message = state_message(job)
        if state is JobState.RUNNING and job.percent is None and not self._reduce():
            bar.setRange(0, 0)  # animated "busy" bar
            bar.setTextVisible(False)
        else:
            bar.setRange(0, 100)
            bar.setValue(job.percent or (100 if state is JobState.DONE else 0))
            bar.setTextVisible(job.percent is not None or state is JobState.DONE)
        bar.setToolTip(job.error or message or state.value)
        status = self.item(row, STATUS_COL)
        if status is not None:
            status.setText(message)
            status.setData(STATE_ROLE, state.value)
            status.setToolTip(job.error or message or state.value)
        clock = self.item(row, TIME_COL)
        if clock is not None:
            clock.setText(elapsed_text(job))
            clock.setToolTip(time_text(job))
        buttons = self.cellWidget(row, BUTTON_COL)
        assert buttons is not None
        cancel, folder = buttons.property("cancel"), buttons.property("folder")
        details = buttons.property("details")
        cancel.setVisible(not state.finished)
        folder.setVisible(state is JobState.DONE and job.output_dir is not None)
        details.setVisible(state is JobState.FAILED)
        if state is JobState.RUNNING and not self._clock.isActive():
            self._clock.start()
        elif not any(j.state is JobState.RUNNING for j in self._jobs.values()):
            self._clock.stop()
        window = self._details.get(job.id)
        if window is not None:
            window.show_job(job)

    def _tick(self) -> None:
        """Once a second: refresh the elapsed time / ETA of running jobs."""
        for job in self._jobs.values():
            if job.state is JobState.RUNNING:
                row = self._row(job)
                item = self.item(row, TIME_COL) if row is not None else None
                if item is not None:
                    item.setText(elapsed_text(job))
                    item.setToolTip(time_text(job))


class JobsPanel(QWidget):
    """The jobs dock's content: a small header (filters, Clear finished) above the table."""

    def __init__(self, manager: JobManager, reduce_motion: Callable[[], bool]) -> None:
        super().__init__()
        self.table = JobTable(manager, reduce_motion)
        self.background = QCheckBox("Background tasks")
        self.background.setToolTip("Thumbnails and cache checks (hidden by default)")
        self.clear_button = QPushButton("Clear finished")
        self.clear_button.setObjectName("flat")
        self.background.toggled.connect(self.table.set_show_background)
        self.clear_button.clicked.connect(self.table.clear_finished)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.addWidget(self.background)
        head.addStretch(1)
        head.addWidget(self.clear_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(head)
        layout.addWidget(self.table, 1)
