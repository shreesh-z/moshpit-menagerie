from __future__ import annotations

import threading

import pytest

from moshpit_menagerie.core.runner import Cancelled, RunnerError, run


def test_captures_stdout() -> None:
    assert run(["echo", "hi"]).stdout.strip() == "hi"


def test_error_has_stderr_tail_and_command() -> None:
    with pytest.raises(RunnerError) as info:
        run(["sh", "-c", "echo boom >&2; exit 3"])
    assert "boom" in str(info.value) and "status 3" in str(info.value)
    assert "sh -c" in str(info.value)


def test_missing_program_is_readable() -> None:
    with pytest.raises(RunnerError, match="Is it installed"):
        run(["definitely-not-a-program"])


def test_progress_blocks_are_parsed() -> None:
    blocks: list[dict[str, str]] = []
    run(
        ["printf", "frame=1\nprogress=continue\nframe=2\nprogress=end\n"], on_progress=blocks.append
    )
    assert [b["frame"] for b in blocks] == ["1", "2"]
    assert blocks[-1]["progress"] == "end"


def test_cancel_terminates() -> None:
    cancel = threading.Event()
    threading.Timer(0.3, cancel.set).start()
    with pytest.raises(Cancelled):
        run(["sleep", "30"], cancel=cancel)


def test_process_streams_binary_and_checks_exit() -> None:
    from moshpit_menagerie.core.runner import Process

    with Process(["head", "-c", "10", "/dev/zero"], stdout=True) as proc:
        assert proc.read_exact(4) == bytes(4)
        assert len(proc.read_exact(100)) == 6  # short read = end of stream
    with pytest.raises(RunnerError, match="status 3"), Process(["sh", "-c", "exit 3"]):
        pass


def test_process_stdin_and_early_stop_are_quiet() -> None:
    from moshpit_menagerie.core.runner import Process

    with Process(["cat"], stdin=True) as proc:
        proc.write(b"hello")
    with Process(["sleep", "30"], stdout=True) as proc:
        proc.stop()  # terminating on purpose is not an error


def test_process_write_to_dead_process_reports_stderr() -> None:
    from moshpit_menagerie.core.runner import Process

    with (
        pytest.raises(RunnerError, match="oops"),
        Process(["sh", "-c", "echo oops >&2; exit 1"], stdin=True) as proc,
    ):
        for _ in range(1000):
            proc.write(bytes(65536))
