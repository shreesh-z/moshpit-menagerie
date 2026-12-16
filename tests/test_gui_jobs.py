from __future__ import annotations

import threading
import time

import pytest

pytest.importorskip("PySide6")
from PySide6.QtWidgets import QProgressBar, QPushButton  # noqa: E402

from moshpit_menagerie.core.runner import Cancelled  # noqa: E402
from moshpit_menagerie.gui import jobs  # noqa: E402
from moshpit_menagerie.gui.jobs import BUTTON_COL, JobContext, JobManager, JobState, JobTable  # noqa: E402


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
    buttons = table.cellWidget(0, BUTTON_COL)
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
    assert table.state_text(0) == "failed" and "ffmpeg exploded" in table.status_text(0)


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


# ------------------------------------------------------------ phase E: queue, details


def test_duration_and_time_helpers() -> None:
    from moshpit_menagerie.gui.jobs import Job, format_duration, state_message, time_text

    assert format_duration(None) == "" and format_duration(75) == "1:15"
    assert format_duration(3700) == "1:01:40" and format_duration(0.4) == "0:00"
    job = Job(1, "x", "render", lambda ctx: None)
    assert job.elapsed() is None and time_text(job) == ""
    job.started, job.state, job.percent = 100.0, JobState.RUNNING, 25
    assert job.elapsed(130.0) == 30.0 and job.eta(130.0) == pytest.approx(90.0)
    assert time_text(job, 130.0) == "0:30 · ~1:30 left"
    job.percent = None
    assert job.eta(130.0) is None and time_text(job, 130.0) == "0:30"
    job.state, job.finished = JobState.DONE, 160.0
    assert job.elapsed() == 60.0 and job.eta() is None
    job.state, job.error = JobState.FAILED, "first line\nsecond"
    assert state_message(job) == "first line"


def test_background_jobs_are_hidden_until_asked_for(manager: JobManager, qtbot) -> None:  # type: ignore[no-untyped-def]
    table = JobTable(manager, lambda: False)
    qtbot.addWidget(table)
    table.show()
    a = manager.submit("Inspect clip.mp4", lambda ctx: 1, kind="inspect")
    b = manager.submit("Render out.mp4", lambda ctx: 1, kind="render")
    qtbot.waitUntil(lambda: a.state.finished and b.state.finished, timeout=5000)
    assert [j.title for j in table.visible_jobs()] == ["Render out.mp4"]
    table.set_show_background(True)
    assert len(table.visible_jobs()) == 2
    table.set_show_background(False)
    assert len(table.visible_jobs()) == 1


def test_clear_finished_and_preview_collapse(manager: JobManager, qtbot) -> None:  # type: ignore[no-untyped-def]
    table = JobTable(manager, lambda: False)
    qtbot.addWidget(table)
    gate = threading.Event()
    p1 = manager.submit("Preview 1", lambda ctx: 1, kind="preview")
    qtbot.waitUntil(lambda: p1.state.finished, timeout=5000)
    p2 = manager.submit("Preview 2", lambda ctx: 1, kind="preview")  # replaces the finished one
    qtbot.waitUntil(lambda: p2.state.finished, timeout=5000)
    assert [j.title for j in table.visible_jobs()] == ["Preview 2"] and table.rowCount() == 1
    running = manager.submit("Render", lambda ctx: gate.wait(5), kind="render")
    qtbot.waitUntil(lambda: running.state is JobState.RUNNING, timeout=5000)
    table.clear_finished()
    assert [j.title for j in table.visible_jobs()] == ["Render"]  # running jobs stay
    assert len(manager.jobs) == 3  # the manager keeps its history (the exit prompt uses it)
    gate.set()
    qtbot.waitUntil(lambda: running.state.finished, timeout=5000)
    assert table.progress_bar(0) is not None  # row bookkeeping survives removals


def test_failed_job_has_details_with_error_and_command(manager: JobManager, qtbot) -> None:  # type: ignore[no-untyped-def]
    from moshpit_menagerie.core.runner import RunnerError
    from moshpit_menagerie.gui.jobs import JobDetails

    table = JobTable(manager, lambda: False)
    qtbot.addWidget(table)
    table.show()

    def boom(ctx: JobContext) -> None:
        raise RunnerError(
            "ffmpeg exited with code 183", ["ffmpeg", "-i", "in put.mp4"], "No such device"
        )

    job = manager.submit("Render x", boom, kind="render")
    qtbot.waitUntil(lambda: job.state.finished, timeout=5000)
    assert job.command == "ffmpeg -i 'in put.mp4'"
    details_button = table.cellWidget(0, BUTTON_COL).property("details")  # type: ignore[union-attr]
    assert not details_button.isHidden()
    details_button.click()
    window = table._details[job.id]
    assert isinstance(window, JobDetails) and window.isVisible() and not window.isModal()
    text = window.text.toPlainText()
    assert "No such device" in text and "ffmpeg -i 'in put.mp4'" in text and "State: failed" in text
    assert window.text.isReadOnly()
    window.copy()
    from PySide6.QtGui import QGuiApplication

    assert "No such device" in QGuiApplication.clipboard().text()
    window.close()


def test_elapsed_time_is_shown_in_the_row(manager: JobManager, qtbot) -> None:  # type: ignore[no-untyped-def]
    table = JobTable(manager, lambda: False)
    qtbot.addWidget(table)
    gate = threading.Event()
    job = manager.submit("Render", lambda ctx: gate.wait(5), kind="render")
    qtbot.waitUntil(lambda: job.state is JobState.RUNNING, timeout=5000)
    table._update(job)
    assert table.item(0, 3).text() == "0:00" and table._clock.isActive()
    gate.set()
    qtbot.waitUntil(lambda: job.state.finished, timeout=5000)
    table._update(job)
    assert not table._clock.isActive()
