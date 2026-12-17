"""The welcome window: a short tutorial page, then one looping example video per effect.

It opens on the first launch (and on every launch until "Do not show on startup" is ticked) and
from Help > Examples and tutorial.  The videos are rendered in the background by
:class:`~moshpit_menagerie.gui.gallery_seed.GallerySeeder`; a page whose video is not ready
yet says so and fills in by itself when it is.  Left/Right (or Back/Next) move through the pages.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QCloseEvent, QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.core import gallery, tools
from moshpit_menagerie.gui.gallery_seed import GallerySeeder
from moshpit_menagerie.gui.icons import set_icon
from moshpit_menagerie.gui.naming import display_name, looks_like
from moshpit_menagerie.gui.player import NO_MPV_ENV
from moshpit_menagerie.gui.ui_state import UiState
from moshpit_menagerie.modes.base import Mode

HIDE_FLAG = "welcome_hidden"
CATEGORY_TEXT = {
    "classic": "Frame editing: reorders, repeats and removes the video's frames.",
    "vector": "Motion vectors: rewrites how every block of the picture moves.",
    "transfer": "Transfer: moves motion from one clip onto another.",
}
INTRO_TITLE = "Welcome to Moshpit Menagerie"
INTRO_HTML = (
    "<p>Datamoshing breaks a video's compression on purpose. Video stores most frames as "
    "<i>changes</i> from the previous one, so removing, repeating or rewriting those changes "
    "makes the picture smear, melt and bleed.</p>"
    "<ol>"
    "<li><b>Open a clip</b> (Ctrl+O, or drop a file into the media bin).</li>"
    "<li><b>Add a mosh effect</b> and set its parameters. The preview updates after you stop "
    "editing and works on a small copy of the clip, so it is quick.</li>"
    "<li>Some effects take a <b>partner clip</b>, a second video to borrow frames or motion "
    "from. Pick one in the Partner clip box.</li>"
    "<li><b>Export</b> (R) renders the full-quality result.</li>"
    "</ol>"
    "<p>The next pages show every effect on a sample clip, below. They are rendered in the "
    "background the first time, so a page may say it is still rendering. Use Next, or the "
    "Left and Right keys. Help &gt; Examples and tutorial opens this window again.</p>"
)


class VideoView(QWidget):
    """A looping, silent video (QtMultimedia), or a plain note when it cannot play."""

    def __init__(self) -> None:
        super().__init__()
        self.path: Path | None = None
        self.player: Any = None
        self.widget: Any = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setMinimumSize(320, 180)
        reason = self._create()
        if self.widget is not None:
            layout.addWidget(self.widget)
        else:
            note = QLabel(f"Video playback is not available here ({reason}).")
            note.setAlignment(Qt.AlignmentFlag.AlignCenter)
            note.setWordWrap(True)
            note.setObjectName("hint")
            layout.addWidget(note)

    def _create(self) -> str:
        """Build the player; returns why not when it cannot be built."""
        if os.environ.get(NO_MPV_ENV) == "1":
            return f"{NO_MPV_ENV}=1"
        try:
            from PySide6.QtMultimedia import QMediaPlayer
            from PySide6.QtMultimediaWidgets import QVideoWidget
        except ImportError as exc:
            return str(exc)
        self.widget = QVideoWidget()
        self.player = QMediaPlayer(self)  # no audio output is attached: always silent
        self.player.setVideoOutput(self.widget)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        return ""

    def play(self, path: Path) -> None:
        """Loop ``path`` (does nothing if it already is the current video)."""
        if path == self.path:
            return
        self.path = path
        if self.player is not None:
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self.player.play()

    def stop(self) -> None:
        self.path = None
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())


class WelcomeWindow(QWidget):
    """Tutorial page + one page per effect; non-modal."""

    def __init__(
        self,
        ui_state: UiState,
        seeder: GallerySeeder,
        modes: list[Mode] | None = None,
    ) -> None:
        super().__init__()
        self.ui_state = ui_state
        self.seeder = seeder
        self.modes = modes if modes is not None else seeder.modes
        self.index = 0  # 0 is the tutorial page, 1.. are the effects
        self.failed: dict[str, str] = {}
        self.setWindowTitle("Examples and tutorial")
        self.resize(760, 700)

        self.title = QLabel()
        self.title.setObjectName("title")
        self.kind = QLabel()
        self.kind.setObjectName("hint")
        self.kind.setWordWrap(True)
        self.body = QLabel()
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.video = VideoView()
        self.note = QLabel()  # shown instead of the video while it cannot play
        self.note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.note.setWordWrap(True)
        self.note.setObjectName("hint")
        self.media = QStackedWidget()
        self.media.addWidget(self.note)
        self.media.addWidget(self.video)

        self.back_button = QPushButton("Back")
        self.next_button = QPushButton("Next")
        self.next_button.setObjectName("primary")
        set_icon(self.back_button, "chevron-left")
        set_icon(self.next_button, "chevron-right")
        self.counter = QLabel()
        self.counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.back_button.clicked.connect(self.back)
        self.next_button.clicked.connect(self.next)

        self.hide_box = QCheckBox("Do not show on startup")
        self.hide_box.setChecked(ui_state.flag(HIDE_FLAG))
        self.hide_box.toggled.connect(self._hide_toggled)
        self.status = QLabel()
        self.status.setObjectName("caption")
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.close)

        nav = QHBoxLayout()
        nav.addWidget(self.back_button)
        nav.addWidget(self.counter, 1)
        nav.addWidget(self.next_button)
        foot = QHBoxLayout()
        foot.addWidget(self.hide_box)
        foot.addWidget(self.status, 1)
        foot.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(self.title)
        layout.addWidget(self.kind)
        layout.addWidget(self.body)
        layout.addWidget(self.media, 1)
        layout.addLayout(nav)
        layout.addLayout(foot)

        seeder.ready.connect(self.set_ready)
        seeder.failed.connect(self.set_failed)
        seeder.progress.connect(self.set_progress)
        seeder.finished.connect(self._seeding_finished)
        self.show_page(0)
        if seeder.running:
            self.status.setText("Rendering the examples in the background...")

    # ------------------------------------------------------------------ pages

    @property
    def page_count(self) -> int:
        return len(self.modes) + 1

    def current_mode(self) -> Mode | None:
        return None if self.index == 0 else self.modes[self.index - 1]

    def current_name(self) -> str:
        mode = self.current_mode()
        return gallery.ORIGINAL if mode is None else mode.name

    def show_page(self, index: int) -> None:
        """Show page ``index`` (clamped); 0 is the tutorial."""
        self.index = max(0, min(index, self.page_count - 1))
        mode = self.current_mode()
        if mode is None:
            self.title.setText(INTRO_TITLE)
            self.kind.setText("")
            self.body.setText(INTRO_HTML)
            self.counter.setText("Introduction")
        else:
            self.title.setText(display_name(mode.name))
            self.kind.setText(CATEGORY_TEXT.get(mode.category, ""))
            partner = (
                "<p><i>This effect uses a second clip, the partner: here it is the second "
                "sample clip.</i></p>"
                if mode.name in gallery.PARTNER_PARAMS
                else ""
            )
            self.body.setText(f"<p>{looks_like(mode)}</p>{partner}")
            self.counter.setText(f"{self.index} of {len(self.modes)}")
        self.back_button.setEnabled(self.index > 0)
        self.next_button.setEnabled(self.index < self.page_count - 1)
        self.refresh_media()

    def next(self) -> None:
        self.show_page(self.index + 1)

    def back(self) -> None:
        self.show_page(self.index - 1)

    def refresh_media(self) -> None:
        """Play the current page's video, or say why there is none."""
        name = self.current_name()
        path = gallery.video_path(self.seeder.dest, name)
        mode = self.current_mode()
        if path.is_file():
            self.video.play(path)
            self.media.setCurrentWidget(self.video)
            return
        self.video.stop()
        if name in self.failed:
            text = (
                f"This example could not be rendered ({self.failed[name]}). "
                "The Log tab has the details."
            )
        elif mode is not None and gallery.needs_ffedit(mode) and tools.find_tool("ffedit") is None:
            text = (
                "This effect needs ffglitch's ffedit, which was not found, so its example "
                "cannot be rendered. Set the ffglitch folder in Settings > ffglitch."
            )
        elif self.seeder.clips is None:
            text = "The sample clips are not installed, so there are no example videos."
        else:
            text = "Rendering this example in the background. It appears here when it is ready."
        self.note.setText(text)
        self.media.setCurrentWidget(self.note)

    # ------------------------------------------------------------------ seeder signals

    def set_ready(self, name: str) -> None:
        self.failed.pop(name, None)
        if name == self.current_name():
            self.refresh_media()

    def set_failed(self, name: str, message: str) -> None:
        self.failed[name] = message
        if name == self.current_name():
            self.refresh_media()

    def set_progress(self, done: int, total: int) -> None:
        if done < total:
            self.status.setText(f"Rendering the examples in the background: {done} of {total}")

    def _seeding_finished(self) -> None:
        self.status.setText("")
        self.refresh_media()

    # ------------------------------------------------------------------ events

    def _hide_toggled(self, checked: bool) -> None:
        self.ui_state.set_flag(HIDE_FLAG, checked)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 (Qt API)
        if event.key() == Qt.Key.Key_Right:
            self.next()
        elif event.key() == Qt.Key.Key_Left:
            self.back()
        elif event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt API)
        self.video.stop()
        super().closeEvent(event)


def should_show_on_start(ui_state: UiState) -> bool:
    """True until the user ticks "Do not show on startup"."""
    return not ui_state.flag(HIDE_FLAG)


__all__ = ["HIDE_FLAG", "WelcomeWindow", "should_show_on_start"]
