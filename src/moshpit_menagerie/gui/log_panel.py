"""A read-only log view fed by the ``moshpit_menagerie`` loggers.

``core/runner.py`` logs every command it runs (``run: ffmpeg ...``) at INFO level; this panel
shows those lines (and warnings) so the user can see exactly what was executed.  Records come
from worker threads, so the handler hands them to the GUI thread through a Qt signal.  The
view keeps the last :data:`MAX_LINES` lines.
"""

from __future__ import annotations

import contextlib
import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QPlainTextEdit

MAX_LINES = 2000
LOGGER_NAME = "moshpit_menagerie"


class _Bridge(QObject):
    line = Signal(str)


class QtLogHandler(logging.Handler):
    """Formats records and emits them as a Qt signal (safe from any thread)."""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.bridge = _Bridge()
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        with contextlib.suppress(RuntimeError):  # the receiving widget was destroyed
            self.bridge.line.emit(self.format(record))


class LogPanel(QPlainTextEdit):
    """The Log dock's content."""

    def __init__(self) -> None:
        super().__init__()
        self.setReadOnly(True)
        self.setMaximumBlockCount(MAX_LINES)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setPlaceholderText("Commands and warnings appear here while the app works.")
        self.setAccessibleName("Log")
        self.handler = QtLogHandler()
        self.handler.bridge.line.connect(self.appendPlainText)
        logger = logging.getLogger(LOGGER_NAME)
        if logger.getEffectiveLevel() > logging.INFO:
            logger.setLevel(logging.INFO)  # the runner's commands are INFO records
        logger.addHandler(self.handler)
        handler = self.handler  # not self: the callback must outlive this widget's wrapper
        self.destroyed.connect(lambda: logger.removeHandler(handler))

    def detach(self) -> None:
        """Stop listening (the window is closing)."""
        logging.getLogger(LOGGER_NAME).removeHandler(self.handler)
