"""The Help menu's windows: keyboard shortcuts, diagnostics and About.

All three are plain non-modal windows.  The shortcut list is generated from the window's
registered ``QAction`` objects when it opens, so it cannot go out of date; the diagnostics reuse
the same check functions as ``moshpit-menagerie doctor`` (as text, not a Rich table).
"""

from __future__ import annotations

import html
from importlib import metadata

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.gui.theme import active_palette

REPO_URL = "https://github.com/shreesh-z/moshpit-menagerie"
DOCS_URL = f"{REPO_URL}/tree/main/docs"
FFGLITCH_URL = "https://ffglitch.org"
LICENSE_NAME = "GPL-3.0-or-later"

# Keys handled inside widgets rather than by a QAction; listed separately and kept short.
CONTEXT_KEYS = (
    ("Step list", "Delete", "Remove the selected step"),
    ("Step list", "Up / Down", "Select the previous / next step"),
    ("Media bin", "Enter", "Load the clip"),
    ("Media bin", "Delete", "Remove the clip from the bin (the file stays)"),
    ("Timeline", "Home / End", "Jump to the start / end"),
    ("Mutate view", "1-4, M, Esc", "Adopt a mutant, mutate again, close"),
)


def app_version() -> str:
    """The installed package version (``unknown`` when run from a bare checkout)."""
    try:
        return metadata.version("moshpit-menagerie")
    except metadata.PackageNotFoundError:
        return "unknown"


def shortcut_rows(actions: list[QAction]) -> list[tuple[str, str, str]]:
    """``(group, keys, action)`` for every action with a shortcut, in menu order.

    The group is the menu the action was added to (stored by the window in the ``menu``
    property), so the list mirrors the menus.
    """
    rows = []
    for action in actions:
        keys = action.shortcut().toString(action.shortcut().SequenceFormat.NativeText)
        if not keys or action.isSeparator():
            continue
        group = str(action.property("menu") or "Other")
        rows.append((group, keys, action.text().replace("&", "").rstrip(".")))
    return rows


class ShortcutsWindow(QWidget):
    """A table of shortcuts generated from the window's actions."""

    def __init__(self, actions: list[QAction]) -> None:
        super().__init__()
        self.setWindowTitle("Keyboard shortcuts")
        self.resize(520, 560)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Where", "Keys", "Action"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAccessibleName("Keyboard shortcuts")
        rows = shortcut_rows(actions) + [(g, k, a) for g, k, a in CONTEXT_KEYS]
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                self.table.setItem(r, c, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.table, 1)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)
        self.rows = rows


class DiagnosticsWindow(QWidget):
    """The ``doctor`` checks as selectable text, with Copy."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Diagnostics")
        self.resize(760, 520)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setPlainText("Running diagnostics...")
        copy = QPushButton("Copy")
        close = QPushButton("Close")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        close.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(copy)
        buttons.addWidget(close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.text, 1)
        layout.addLayout(buttons)

    def set_report(self, report: str) -> None:
        self.text.setPlainText(report)


def diagnostics_report() -> str:
    """Run the same checks as ``moshpit-menagerie doctor`` and format them as plain text.

    This can take a few seconds (it probes ffmpeg and imports torch/OpenCV), so call it from a
    background job.
    """
    from moshpit_menagerie import cli
    from moshpit_menagerie.core import config as cfg
    from moshpit_menagerie.core import hw

    checks = cli.tool_checks(None)
    profile = hw.detect(ffmpeg=cli._ffmpeg_path(None))
    checks += cli.gpu_checks(profile) + cli.python_gpu_checks()
    lines = [f"moshpit-menagerie {app_version()}", f"Config file: {cfg.config_path()}", ""]
    for check in checks:
        lines.append(f"[{'ok' if check.ok else 'MISSING'}] {check.name}")
        lines += [f"      {part}" for part in check.detail.splitlines() if part]
        if not check.ok and check.fix:
            lines.append(f"      fix: {check.fix}")
    lines += [
        "",
        *(f"note: {n}" for n in profile.notes),
        f"Selected GPU backend: {profile.backend}",
    ]
    return "\n".join(lines)


class AboutWindow(QWidget):
    """Version, licence and links (ffglitch is a separate project)."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("About Moshpit Menagerie")
        self.resize(460, 300)
        self.label = QLabel(about_html())
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setWordWrap(True)
        colours = self.label.palette()
        colours.setColor(QPalette.ColorRole.Link, QColor(active_palette().accent_alt))
        self.label.setPalette(colours)
        self.label.setOpenExternalLinks(True)
        self.label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label, 1)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)


def about_html() -> str:
    """The About text (HTML, with clickable links)."""
    return (
        f"<h2>Moshpit Menagerie {html.escape(app_version())}</h2>"
        "<p>A datamoshing toolkit: edit the motion vectors and frame structure of a video's "
        "compressed bitstream.</p>"
        f"<p>Licence: {LICENSE_NAME}.<br>"
        f'Source and issues: <a href="{REPO_URL}">{REPO_URL}</a></p>'
        f'<p>Motion-vector modes use <a href="{FFGLITCH_URL}">ffglitch</a>, a separate project '
        "that is not part of, bundled with, or endorsed by this one: install it yourself and "
        "point Settings at its folder.</p>"
    )
