"""The single place where subprocesses are started.

Every ffmpeg / ffgac / ffedit / nvidia-smi call goes through :func:`run` (or
:func:`run_pipeline` for ``a | b``), which

* logs the exact command line,
* streams ``-progress pipe:1`` key=value blocks to a callback,
* can be cancelled from another thread, and
* raises :class:`RunnerError` carrying the tail of stderr.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shlex
import subprocess
import threading
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

log = logging.getLogger("moshpit_menagerie.runner")

ProgressCallback = Callable[[dict[str, str]], None]
STDERR_TAIL_LINES = 20


class RunnerError(RuntimeError):
    """A subprocess failed, could not start, or was cancelled."""

    def __init__(self, message: str, cmd: Sequence[str], stderr_tail: str = "") -> None:
        detail = f"{message}\n  command: {shlex.join(cmd)}"
        if stderr_tail:
            detail += f"\n  stderr (last lines):\n{_indent(stderr_tail)}"
        super().__init__(detail)
        self.cmd = list(cmd)
        self.stderr_tail = stderr_tail


class Cancelled(RunnerError):
    """The job was cancelled through its ``cancel`` event."""


@dataclass(frozen=True)
class RunResult:
    """Outcome of a finished command."""

    returncode: int
    stdout: str
    stderr_tail: str


def run(
    cmd: Sequence[str | Path],
    *,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    check: bool = True,
    env: Mapping[str, str] | None = None,
) -> RunResult:
    """Run one command to completion; see :func:`run_pipeline` for the parameters."""
    return run_pipeline([cmd], on_progress=on_progress, cancel=cancel, check=check, env=env)


def run_pipeline(
    cmds: Sequence[Sequence[str | Path]],
    *,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    check: bool = True,
    env: Mapping[str, str] | None = None,
) -> RunResult:
    """Run ``cmds`` connected like a shell pipe (``a | b | c``).

    Parameters
    ----------
    cmds
        Programs and arguments, never passed through a shell.  stdout of each
        feeds stdin of the next; stdout of the last is captured.
    on_progress
        Called with a dict for every complete ``-progress`` block (ends at the
        ``progress=`` line) written by the *last* command.
    cancel
        Set this event from another thread to terminate every process.
    check
        Raise :class:`RunnerError` if any process exits non-zero.
    env
        Extra environment variables for every process (added to the current environment).

    Returns
    -------
    RunResult
        Exit status of the last process, its full stdout, and its stderr tail.
    """
    argvs = [[str(part) for part in cmd] for cmd in cmds]
    log.info("run: %s", " | ".join(shlex.join(argv) for argv in argvs))
    procs = _spawn(argvs, {**os.environ, **env} if env else None)
    tails = [deque[str](maxlen=STDERR_TAIL_LINES) for _ in procs]
    drains = [
        threading.Thread(target=_drain, args=(p, t), daemon=True)
        for p, t in zip(procs, tails, strict=True)
    ]
    for drain in drains:
        drain.start()
    stop = threading.Event()
    if cancel is not None:
        threading.Thread(target=_watch_cancel, args=(procs, cancel, stop), daemon=True).start()

    stdout_lines: list[str] = []
    block: dict[str, str] = {}
    last_out = procs[-1].stdout
    assert last_out is not None
    for line in last_out:
        stdout_lines.append(line)
        _collect_progress(line, block, on_progress)
    for proc in procs:
        proc.wait()
    for drain in drains:
        drain.join()
    stop.set()

    last_tail = "".join(tails[-1])
    if cancel is not None and cancel.is_set():
        raise Cancelled("Cancelled by user.", argvs[-1], last_tail)
    if check:
        _raise_on_failure(argvs, procs, tails)
    return RunResult(procs[-1].returncode, "".join(stdout_lines), last_tail)


def _spawn(argvs: list[list[str]], env: Mapping[str, str] | None) -> list[subprocess.Popen[str]]:
    """Start every process, wiring stdout -> stdin; kill all if one cannot start."""
    procs: list[subprocess.Popen[str]] = []
    stdin: int | IO[str] = subprocess.DEVNULL
    for argv in argvs:
        try:
            proc = subprocess.Popen(
                argv,
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                env=env,
            )
        except OSError as exc:
            for started in procs:
                started.kill()
            msg = f"Could not start {argv[0]!r}: {exc}. Is it installed?"
            raise RunnerError(msg, argv) from exc
        if procs and procs[-1].stdout is not None:
            procs[-1].stdout.close()  # the child owns it now; lets SIGPIPE propagate
        procs.append(proc)
        stdin = proc.stdout  # type: ignore[assignment]
    return procs


def _raise_on_failure(
    argvs: list[list[str]], procs: list[subprocess.Popen[str]], tails: list[deque[str]]
) -> None:
    """Raise for the first failing process, preferring the most downstream one."""
    for argv, proc, tail in reversed(list(zip(argvs, procs, tails, strict=True))):
        if proc.returncode != 0:
            message = f"{argv[0]} exited with status {proc.returncode}."
            raise RunnerError(message, argv, "".join(tail))


def _watch_cancel(
    procs: list[subprocess.Popen[str]], cancel: threading.Event, stop: threading.Event
) -> None:
    """Terminate all ``procs`` when ``cancel`` is set (exit quietly when ``stop`` is)."""
    while not stop.is_set():
        if cancel.wait(0.1):
            for proc in procs:
                proc.terminate()
            return


def _collect_progress(line: str, block: dict[str, str], cb: ProgressCallback | None) -> None:
    """Accumulate ``key=value`` lines; fire ``cb`` when a block ends."""
    key, sep, value = line.strip().partition("=")
    if not sep:
        return
    block[key] = value
    if key == "progress":
        if cb is not None:
            cb(dict(block))
        block.clear()


def _drain(proc: subprocess.Popen[str], tail: deque[str]) -> None:
    """Read stderr continuously so the child never blocks on a full pipe."""
    assert proc.stderr is not None
    for line in proc.stderr:
        tail.append(line)


def _indent(text: str) -> str:
    return "\n".join("    " + line for line in text.rstrip().splitlines())


class Process:
    """A running subprocess whose stdin and/or stdout carry binary data (raw video).

    Use as a context manager.  Leaving normally waits for the process and raises
    :class:`RunnerError` (with the stderr tail) if it failed; leaving because of an
    exception, or calling :meth:`stop`, terminates it quietly.  Cancellation works like
    :func:`run`.
    """

    def __init__(
        self,
        cmd: Sequence[str | Path],
        *,
        stdin: bool = False,
        stdout: bool = False,
        cancel: threading.Event | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.argv = [str(part) for part in cmd]
        self.cancel = cancel
        self._stopped = False
        log.info("run: %s", shlex.join(self.argv))
        try:
            self.proc = subprocess.Popen(
                self.argv,
                stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                stdout=subprocess.PIPE if stdout else subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env={**os.environ, **env} if env else None,
            )
        except OSError as exc:
            msg = f"Could not start {self.argv[0]!r}: {exc}. Is it installed?"
            raise RunnerError(msg, self.argv) from exc
        self._tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        self._drain = threading.Thread(target=self._drain_stderr, daemon=True)
        self._drain.start()
        self._done = threading.Event()
        if cancel is not None:
            procs = [self.proc]
            threading.Thread(
                target=_watch_cancel, args=(procs, cancel, self._done), daemon=True
            ).start()

    def read_exact(self, size: int) -> bytes:
        """Read ``size`` bytes of stdout; a short result (or ``b""``) means end of stream."""
        assert self.proc.stdout is not None
        return self.proc.stdout.read(size)

    def write(self, data: bytes | memoryview) -> None:
        """Write to stdin; a dead process turns into a readable :class:`RunnerError`."""
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(data)
        except BrokenPipeError:
            self.finish()  # raises with the stderr tail if the exit status is bad
            raise RunnerError("The process closed its input early.", self.argv) from None

    def finish(self) -> None:
        """Close stdin, wait for exit and raise if the process failed or was cancelled."""
        if self.proc.stdin is not None and not self.proc.stdin.closed:
            with contextlib.suppress(BrokenPipeError):
                self.proc.stdin.close()
        self.proc.wait()
        self._drain.join()
        self._done.set()
        tail = "".join(self._tail)
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled("Cancelled by user.", self.argv, tail)
        if self.proc.returncode != 0 and not self._stopped:
            raise RunnerError(f"{self.argv[0]} exited with status {self.proc.returncode}.",
                              self.argv, tail)  # fmt: skip

    def stop(self) -> None:
        """Terminate the process without treating that as an error."""
        self._stopped = True
        self.proc.terminate()
        for stream in (self.proc.stdin, self.proc.stdout):
            if stream is not None:
                with contextlib.suppress(BrokenPipeError, OSError):
                    stream.close()
        self.proc.wait()
        self._drain.join()
        self._done.set()

    def __enter__(self) -> Process:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if exc_type is not None:
            self.stop()
        else:
            self.finish()

    def _drain_stderr(self) -> None:
        assert self.proc.stderr is not None
        for raw in self.proc.stderr:
            self._tail.append(raw.decode(errors="replace"))
