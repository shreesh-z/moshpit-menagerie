from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QProgressBar, QPushButton  # noqa: E402

from moshpit_menagerie.core.runner import Cancelled  # noqa: E402
from moshpit_menagerie.gui import jobs  # noqa: E402
from moshpit_menagerie.gui.jobs import JobContext, JobManager, JobState, JobTable  # noqa: E402


@pytest.fixture
def manager(qtbot) -> JobManager:  # type: ignore[no-untyped-def]
    m = JobManager(threads=3)
    yield m  # type: ignore[misc]
    m.cancel_all()
    m.wait(5000)


def test_pool_size_follows_the_core_count(monkeypatch: pytest.MonkeyPatch) -> None:
    for cores, expected in ((1, 2), (4, 2), (8, 4), (64, 4), (None, 2)):
        monkeypatch.setattr(jobs.os, "cpu_count", lambda c=cores: c)
        assert jobs.default_thread_count() == expected


def test_result_is_delivered_on_the_gui_thread(manager: JobManager, qtbot) -> None:  # type: ignore[no-untyped-def]
    threads: list[str] = []
    main = threading.current_thread().name

    def work(ctx: JobContext) -> int:
        threads.append(threading.current_thread().name)
        return 42

    done: list[object] = []
    job = manager.submit(
        "answer",
        work,
        on_done=lambda j: (done.append(j.result), threads.append(threading.current_thread().name)),
    )
    qtbot.waitUntil(lambda: bool(done), timeout=5000)
    assert done == [42] and job.state is JobState.DONE and job.percent == 100
    assert (
        threads[0] != main and threads[1] == main
    )  # worked in the pool, called back on the GUI thread


def test_progress_becomes_a_percentage() -> None:
    job = jobs.Job(1, "p", "task", lambda ctx: None, expected_frames=100)
    reported: list[int | None] = []
    ctx = JobContext(job, lambda j: reported.append(j.percent))
    for frame, expected in (("10", 10), ("50", 50), ("90", 90), ("400", 99)):  # capped until done
        ctx.on_progress({"frame": frame, "progress": "continue"})
        assert job.percent == expected
    assert job.message == "frame 400 of ~100"
    ctx.on_progress({"speed": "2x"})  # no frame key: ignored
    ctx.on_progress({"frame": "N/A"})
    assert reported == [10, 50, 90, 99]
    unknown = jobs.Job(
        2, "q", "task", lambda ctx: None
    )  # no expected total: a busy bar, no percent
    JobContext(unknown, lambda j: None).on_progress({"frame": "7"})
    assert unknown.percent is None and unknown.message == "frame 7"


def test_manager_reports_the_final_state_even_if_updates_coalesce(
    manager: JobManager, qtbot
) -> None:  # type: ignore[no-untyped-def]
    def work(ctx: JobContext) -> None:
        for frame in range(1, 200):
            ctx.on_progress({"frame": str(frame)})

    job = manager.submit("p", work, expected_frames=200)
    qtbot.waitUntil(lambda: job.state is JobState.DONE, timeout=5000)
    assert job.percent == 100


def test_failures_are_captured_not_raised(manager: JobManager, qtbot) -> None:  # type: ignore[no-untyped-def]
    def boom(ctx: JobContext) -> None:
        raise ValueError("kaboom\nwith details")

    job = manager.submit("bad", boom)
    qtbot.waitUntil(lambda: job.state.finished, timeout=5000)
    assert job.state is JobState.FAILED and job.error.startswith("kaboom")
    after = manager.submit("fine", lambda ctx: 1)  # the pool survives
    qtbot.waitUntil(lambda: after.state.finished, timeout=5000)
    assert after.state is JobState.DONE


def test_cancel_running_and_queued_jobs(manager: JobManager, qtbot) -> None:  # type: ignore[no-untyped-def]
    started = threading.Event()

    def slow(ctx: JobContext) -> None:
        started.set()
        while not ctx.cancel.is_set():
            time.sleep(0.01)
        raise Cancelled("stopped", [])

    running = manager.submit("slow", slow)
    qtbot.waitUntil(started.is_set, timeout=5000)
    manager.cancel(running)
    qtbot.waitUntil(lambda: running.state.finished, timeout=5000)
    assert running.state is JobState.CANCELLED

    single = JobManager(threads=1)
    blocker = single.submit("blocker", slow)
    queued = single.submit("queued", lambda ctx: "never")
    single.cancel(queued)
    single.cancel(blocker)
    single.wait(5000)
    qtbot.waitUntil(lambda: queued.state.finished and blocker.state.finished, timeout=5000)
    assert queued.state is JobState.CANCELLED and queued.result is None


def test_latest_wins_cancels_earlier_jobs_of_the_same_kind(manager: JobManager, qtbot) -> None:  # type: ignore[no-untyped-def]
    release = threading.Event()

    def wait_for_cancel(ctx: JobContext) -> str:
        release.wait(5)
        return "old"

    first = manager.submit("first", wait_for_cancel, kind="preview")
    second = manager.submit("second", lambda ctx: "new", kind="preview", cancel_same_kind=True)
    other = manager.submit("other kind", lambda ctx: "x", kind="render", cancel_same_kind=True)
    assert first.cancel.is_set() and not second.cancel.is_set() and not other.cancel.is_set()
    release.set()
    qtbot.waitUntil(lambda: all(j.state.finished for j in (first, second, other)), timeout=5000)
    assert first.state is JobState.CANCELLED and second.state is JobState.DONE


def test_queue_table_rows_buttons_and_reduce_motion(manager: JobManager, qtbot, tmp_path) -> None:  # type: ignore[no-untyped-def]
    reduce = [False]
    table = JobTable(manager, lambda: reduce[0])
    qtbot.addWidget(table)
    table.show()
    gate = threading.Event()
    job = manager.submit("render x", lambda ctx: gate.wait(5), output_dir=tmp_path)
    qtbot.waitUntil(lambda: job.state is JobState.RUNNING, timeout=5000)
    bar = table.progress_bar(0)
    assert isinstance(bar, QProgressBar) and (bar.minimum(), bar.maximum()) == (
        0,
        0,
    )  # busy animation
    buttons = table.cellWidget(0, 3)
    cancel, folder = buttons.property("cancel"), buttons.property("folder")  # type: ignore[union-attr]
    assert isinstance(cancel, QPushButton) and not cancel.isHidden() and folder.isHidden()
    reduce[0] = True  # reduced motion: a determinate bar with text instead of the animation
    table._update(job)
    assert (bar.minimum(), bar.maximum()) == (0, 100)
    gate.set()
    qtbot.waitUntil(lambda: job.state is JobState.DONE, timeout=5000)
    assert cancel.isHidden() and not folder.isHidden() and table.rowCount() == 1


def test_failed_job_shows_its_error_in_the_row(manager: JobManager, qtbot) -> None:  # type: ignore[no-untyped-def]
    table = JobTable(manager, lambda: False)
    qtbot.addWidget(table)

    def boom(ctx: JobContext) -> None:
        raise RuntimeError("ffmpeg exploded")

    job = manager.submit("will fail", boom)
    qtbot.waitUntil(lambda: job.state.finished, timeout=5000)
    bar = table.progress_bar(0)
    assert "ffmpeg exploded" in bar.toolTip()
    assert table.status_text(0).startswith("failed") and "ffmpeg exploded" in table.status_text(0)


def test_shutdown_drops_callbacks_of_jobs_that_finish_afterwards(qtbot) -> None:  # type: ignore[no-untyped-def]
    manager = JobManager(threads=2)
    started, release = threading.Event(), threading.Event()
    called: list[str] = []

    def slow(ctx: JobContext) -> str:
        started.set()
        release.wait(5)  # ignores cancellation for a moment, like a long ffmpeg call
        return "late"

    job = manager.submit("late", slow, on_done=lambda j: called.append(j.title))
    qtbot.waitUntil(started.is_set, timeout=5000)
    release.set()
    manager.shutdown()
    qtbot.wait(100)  # let any queued completion signal be delivered
    assert called == [] and job.state.finished
    ignored = manager.submit("after", lambda ctx: 1, on_done=lambda j: called.append("after"))
    manager.wait(5000)
    qtbot.wait(100)
    assert called == [] and ignored.state.finished
