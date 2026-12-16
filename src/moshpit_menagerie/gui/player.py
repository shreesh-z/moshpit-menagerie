"""Video playback: an embedded libmpv widget, plus the transport bar with the A/B toggle.

The viewer can also show the partner clip (the second video that modes such as ``cross_mosh`` or
``transfer`` borrow from) through the "Partner" view, so the user sees both inputs.

``MpvVideo`` embeds mpv in a native child window through ``wid``.  That needs X11 (or
XWayland), which is why the launcher sets ``QT_QPA_PLATFORM=xcb`` on Wayland.  Qt resets the
process locale and libmpv crashes unless ``LC_NUMERIC`` is ``C``, so it is set right before mpv
is created.  mpv's default GPU context ("auto") picks its Wayland backend whenever
``WAYLAND_DISPLAY`` is set, and that backend ignores ``wid`` and opens a separate window; under
XWayland the X11/EGL context is therefore requested explicitly.  Closing mpv's window (or any
libmpv failure) shuts the libmpv core down; the widget notices, reports it, and starts a fresh
player the next time a clip is loaded, played or seeked.

If python-mpv/libmpv cannot be used (or ``MOSHPIT_MENAGERIE_NO_MPV=1``, or Qt runs on the
``offscreen`` platform as in the tests) a :class:`NullVideo` with the same interface is used, so
the rest of the GUI keeps working and says what is missing.
"""

from __future__ import annotations

import locale
import logging
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontDatabase,
    QGuiApplication,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.gui.icons import pixmap, set_icon
from moshpit_menagerie.gui.theme import SPACE_S, active_palette

log = logging.getLogger("moshpit_menagerie.gui.player")
NO_MPV_ENV = "MOSHPIT_MENAGERIE_NO_MPV"


def mpv_unavailable_reason() -> str | None:
    """Why mpv cannot be embedded here, or ``None`` if it can."""
    if os.environ.get(NO_MPV_ENV) == "1":
        return f"{NO_MPV_ENV}=1"
    if QGuiApplication.platformName() == "offscreen":
        return "the Qt 'offscreen' platform has no native windows"
    if QGuiApplication.platformName() == "wayland":
        return "mpv can only be embedded through X11; start with QT_QPA_PLATFORM=xcb"
    try:
        import mpv  # noqa: F401
    except (ImportError, OSError) as exc:
        return f"python-mpv/libmpv could not be loaded ({exc}); install `mpv` and python-mpv"
    return None


def embed_options(env: Mapping[str, str]) -> dict[str, str]:
    """Extra mpv options that make ``wid`` embedding work in this session.

    Parameters
    ----------
    env : Mapping[str, str]
        The process environment.

    Returns
    -------
    dict[str, str]
        ``{"gpu_context": "x11egl"}`` in a Wayland session (we run under XWayland there),
        otherwise nothing: on plain X11 mpv's automatic choice already embeds correctly.
    """
    return {"gpu_context": "x11egl"} if env.get("WAYLAND_DISPLAY") else {}


class BaseVideo(QWidget):
    """Common interface of the real and the null video widget."""

    positionChanged = Signal(float)
    durationChanged = Signal(float)
    playingChanged = Signal(bool)
    loaded = Signal(str)
    errorOccurred = Signal(str)

    fps = 25.0

    def load(self, path: Path, start: float = 0.0, paused: bool = True) -> None: ...
    def toggle_pause(self) -> None: ...
    def set_paused(self, paused: bool) -> None: ...
    def step(self, frames: int) -> None: ...
    def seek(self, seconds: float) -> None: ...
    def position(self) -> float:
        return 0.0

    def duration(self) -> float:
        return 0.0

    def is_playing(self) -> bool:
        return False

    def unload(self) -> None:
        """Stop and forget the current clip (back to "nothing loaded")."""

    def shutdown(self) -> None: ...


class NullVideo(BaseVideo):
    """A stand-in that tracks position and duration without drawing video."""

    def __init__(self, reason: str = "") -> None:
        super().__init__()
        self.reason = reason
        self.setMinimumSize(240, 135)
        self._path: Path | None = None
        self._pos = 0.0
        self._dur = 0.0
        self._playing = False

    def load(self, path: Path, start: float = 0.0, paused: bool = True) -> None:
        info = probe(path)
        self._path, self._dur, self.fps = path, info.duration, float(info.fps)
        self._pos, self._playing = start, not paused
        self.durationChanged.emit(self._dur)
        self.positionChanged.emit(self._pos)
        self.playingChanged.emit(self._playing)
        self.loaded.emit(str(path))
        self.update()

    def unload(self) -> None:
        self._path, self._dur, self._pos, self._playing = None, 0.0, 0.0, False
        self.durationChanged.emit(0.0)
        self.positionChanged.emit(0.0)
        self.playingChanged.emit(False)
        self.update()

    def toggle_pause(self) -> None:
        self.set_paused(self._playing)

    def set_paused(self, paused: bool) -> None:
        self._playing = not paused
        self.playingChanged.emit(self._playing)

    def step(self, frames: int) -> None:
        self.seek(self._pos + frames / self.fps)

    def seek(self, seconds: float) -> None:
        self._pos = min(max(seconds, 0.0), self._dur or seconds)
        self.positionChanged.emit(self._pos)

    def position(self) -> float:
        return self._pos

    def duration(self) -> float:
        return self._dur

    def is_playing(self) -> bool:
        return self._playing

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802 (Qt API)
        painter = QPainter(self)
        pal = active_palette()
        painter.fillRect(self.rect(), QColor(pal.deep))
        name = self._path.name if self._path else "no clip"
        painter.setPen(QColor(pal.text))
        painter.drawText(self.rect().adjusted(0, 0, 0, -18), Qt.AlignmentFlag.AlignCenter, name)
        if self.reason:  # the "why" is a caption: smaller and muted
            small = QFont(painter.font())
            small.setPointSizeF(max(small.pointSizeF() - 1.5, 7))
            painter.setFont(small)
            painter.setPen(QColor(pal.text_muted))
            painter.drawText(
                self.rect().adjusted(0, 24, 0, 0),
                Qt.AlignmentFlag.AlignCenter,
                f"Video preview unavailable: {self.reason}",
            )
        painter.end()


class MpvVideo(BaseVideo):
    """libmpv embedded through ``wid`` (created lazily, once the window exists)."""

    def __init__(self, loop: bool = False) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setMinimumSize(240, 135)
        self._loop = loop
        self._mpv: Any = None
        self._pos = 0.0
        self._dur = 0.0
        self._playing = False
        self._last: Path | None = None  # what to reload if the core goes away

    def _ensure(self) -> Any:
        if self._mpv is not None:
            return self._mpv
        import mpv

        locale.setlocale(locale.LC_NUMERIC, "C")  # libmpv crashes without this once Qt ran
        player = mpv.MPV(
            wid=str(int(self.winId())), vo="gpu", hwdec="auto-safe", keep_open="yes", pause=True,
            osc="no", input_default_bindings="no", input_vo_keyboard="no", audio="no",
            loop_file="inf" if self._loop else "no", **embed_options(os.environ),
        )  # fmt: skip
        player.observe_property("time-pos", self._on_pos)
        player.observe_property("duration", self._on_duration)
        player.observe_property("pause", self._on_pause)
        self._mpv = player
        return player

    # mpv calls these on its own thread; Signal.emit queues them to the GUI thread
    def _on_pos(self, _name: str, value: float | None) -> None:
        if value is not None:
            self._pos = float(value)
            self.positionChanged.emit(self._pos)

    def _on_duration(self, _name: str, value: float | None) -> None:
        if value is not None:
            self._dur = float(value)
            self.durationChanged.emit(self._dur)

    def _on_pause(self, _name: str, value: bool | None) -> None:
        self._playing = value is False
        self.playingChanged.emit(self._playing)

    def load(self, path: Path, start: float = 0.0, paused: bool = True) -> None:
        try:
            player = self._ensure()
            player.pause = paused
            player.loadfile(str(path), start=f"{max(start, 0.0):.3f}")
            self._last = path
            try:
                self.fps = float(probe(path).fps)
            except Exception:  # noqa: BLE001 - fps only matters for stepping labels
                self.fps = 25.0
            self.loaded.emit(str(path))
        except Exception as exc:  # noqa: BLE001 - never crash the GUI over a player error
            self._drop_player()
            self.errorOccurred.emit(f"mpv could not play {path.name}: {exc}")

    def unload(self) -> None:
        self._last = None  # nothing to reload if the player dies later
        self._pos = self._dur = 0.0
        if self._mpv is not None:
            try:
                self._mpv.command("stop")
            except Exception as exc:  # noqa: BLE001 - a broken player is dropped, not fatal
                log.debug("stopping mpv failed: %s", exc)
                self._drop_player()
        self._playing = False
        self.durationChanged.emit(0.0)
        self.positionChanged.emit(0.0)
        self.playingChanged.emit(False)

    # ---- calls into a player that may have died (its window was closed, libmpv failed) ----

    def _drop_player(self) -> None:
        """Forget the current libmpv instance; the next request builds a new one."""
        player, self._mpv = self._mpv, None
        self._playing = False
        self.playingChanged.emit(False)
        if player is not None:
            try:
                player.terminate()
            except Exception as exc:  # noqa: BLE001 - it is already broken; just log
                log.debug("terminating a dead mpv failed: %s", exc)

    def _call(
        self, action: Callable[[Any], None], resume_paused: bool, start: float | None = None
    ) -> None:
        """Run ``action(player)``; if the player is gone, say so and reload the clip instead.

        ``resume_paused`` is the pause state the reloaded clip starts in, ``start`` where it
        starts (default: where it was).
        """
        if self._mpv is not None:
            try:
                action(self._mpv)
                return
            except (SystemError, OSError) as exc:  # mpv.ShutdownError is a SystemError
                log.warning("mpv stopped responding (%s); restarting it", exc)
                self._drop_player()
        if self._last is not None:
            self.errorOccurred.emit(
                "The video player had stopped (its window was closed?); restarted it."
            )
            self.load(self._last, start=self._pos if start is None else start, paused=resume_paused)

    def toggle_pause(self) -> None:
        self._call(lambda p: setattr(p, "pause", not p.pause), resume_paused=False)

    def set_paused(self, paused: bool) -> None:
        self._call(lambda p: setattr(p, "pause", paused), resume_paused=paused)

    def step(self, frames: int) -> None:
        def run(player: Any) -> None:
            player.pause = True
            for _ in range(abs(frames)):
                if frames > 0:
                    player.frame_step()
                else:
                    player.frame_back_step()

        self._call(run, resume_paused=True)

    def seek(self, seconds: float) -> None:
        self._call(
            lambda p: p.seek(max(seconds, 0.0), reference="absolute", precision="exact"),
            resume_paused=True,
            start=seconds,
        )

    def position(self) -> float:
        return self._pos

    def duration(self) -> float:
        return self._dur

    def is_playing(self) -> bool:
        return self._playing

    def shutdown(self) -> None:
        if self._mpv is not None:
            self._mpv.terminate()
            self._mpv = None


def make_video(loop: bool = False) -> BaseVideo:
    """The real widget if mpv can be embedded, else a :class:`NullVideo` that says why."""
    reason = mpv_unavailable_reason()
    if reason is None:
        return MpvVideo(loop=loop)
    log.info("Video preview disabled: %s", reason)
    return NullVideo(reason)


def timecode(seconds: float) -> str:
    """``83.4`` -> ``01:23.40``."""
    minutes, rest = divmod(max(seconds, 0.0), 60)
    return f"{int(minutes):02d}:{rest:05.2f}"


class EmptyState(QWidget):
    """What the video area shows before a clip is loaded: an icon, a hint and an Open button.

    The mpv window is a native child that cannot receive drops, so the drop target for "drop a
    video here" is this plain Qt page (it is replaced by the player once a clip is loaded).
    """

    openRequested = Signal()
    filesDropped = Signal(list)  # list[Path]

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("emptyState")
        self.setAcceptDrops(True)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title = QLabel("Drop a video here")
        self.title.setObjectName("title")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint = QLabel("or press Ctrl+O")
        self.hint.setObjectName("hint")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.button = QPushButton("Open video...")
        self.button.clicked.connect(self.openRequested)
        layout = QVBoxLayout(self)
        layout.setSpacing(SPACE_S)
        layout.addStretch(1)
        for widget in (self.icon, self.title, self.hint):
            layout.addWidget(widget)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)
        self.refresh_icon()

    def refresh_icon(self) -> None:
        self.icon.setPixmap(
            pixmap("upload", active_palette().text_muted).scaled(
                56,
                56,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def set_preparing(self, name: str | None) -> None:
        """Show "Preparing <name>..." while the first clip's proxy is being built."""
        busy = name is not None
        self.title.setText(f"Preparing {name}..." if busy else "Drop a video here")
        self.hint.setText("This only takes a moment the first time" if busy else "or press Ctrl+O")
        self.button.setVisible(not busy)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 (Qt API)
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 (Qt API)
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.filesDropped.emit(paths)
        else:
            event.ignore()


class PlayerPanel(QWidget):
    """Video + transport bar + a segmented Original | Moshed | Partner switch.

    Original and Moshed are the 480p proxy and the latest preview; Partner is the second clip
    a mode borrows from.  Moshed is disabled until a preview exists, Partner until a partner
    clip has been prepared.  ``view()`` says which one is on screen (``"A"``, ``"B"``, ``"P"``).
    """

    positionChanged = Signal(float)
    showing = Signal(str)  # "A", "B" or "P" (the partner clip)
    error = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.video = make_video()
        frame = QFrame()
        frame.setObjectName("videoFrame")
        box = QVBoxLayout(frame)
        box.setContentsMargins(3, 3, 3, 3)
        box.addWidget(self.video)

        self.back = self._button("step-back", "Step back one frame", "Left")
        self.play = self._button("play", "Play / pause", "Space")
        self.forward = self._button("step-forward", "Step forward one frame", "Right")
        self.original_btn = self._segment("Original", "first", "Show the original clip")
        self.moshed_btn = self._segment("Moshed", "mid", "Show the moshed preview")
        self.partner_btn = self._segment("Partner", "last", "Show the partner clip")
        self.views = QButtonGroup(self)
        self.views.setExclusive(True)
        for button in (self.original_btn, self.moshed_btn, self.partner_btn):
            self.views.addButton(button)
        self.seekbar = QSlider(Qt.Orientation.Horizontal)
        self.seekbar.setRange(0, 1000)
        self.seekbar.setMinimumHeight(32)
        mono = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        self.clock = QLabel("00:00.00 / 00:00.00")
        self.clock.setFont(mono)  # fixed-width digits: the clock does not jitter while playing
        self.frame_label = QLabel("frame 0 / 0")
        self.frame_label.setObjectName("caption")
        self.frame_label.setFont(mono)

        switch = QHBoxLayout()
        switch.setSpacing(0)
        for button in (self.original_btn, self.moshed_btn, self.partner_btn):
            switch.addWidget(button)
        switch.addStretch(1)
        times = QVBoxLayout()
        times.setSpacing(0)
        times.addWidget(self.clock, 0, Qt.AlignmentFlag.AlignRight)
        times.addWidget(self.frame_label, 0, Qt.AlignmentFlag.AlignRight)
        bar = QHBoxLayout()
        for widget in (self.back, self.play, self.forward):
            bar.addWidget(widget)
        bar.addWidget(self.seekbar, 1)
        bar.addLayout(times)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACE_S)
        self.empty = EmptyState()
        self.stack = QStackedWidget()  # page 0: empty state, page 1: the player
        self.stack.addWidget(self.empty)
        self.stack.addWidget(frame)
        layout.addLayout(switch)
        layout.addWidget(self.stack, 1)
        layout.addLayout(bar)

        self.a: Path | None = None
        self.b: Path | None = None
        self.partner: Path | None = None
        self.partner_name = ""
        self._has_clip = False
        self.partner_on = False
        self.current = "A"
        self._seeking = False
        self.back.clicked.connect(lambda: self.video.step(-1))
        self.forward.clicked.connect(lambda: self.video.step(1))
        self.play.clicked.connect(self.video.toggle_pause)
        self.original_btn.clicked.connect(lambda: self.show_view("A"))
        self.moshed_btn.clicked.connect(lambda: self.show_view("B"))
        self.partner_btn.clicked.connect(lambda: self.show_view("P"))
        self.seekbar.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.seekbar.sliderReleased.connect(self._seek_released)
        self.video.positionChanged.connect(self._on_position)
        self.video.durationChanged.connect(lambda _d: self._on_duration())
        self.video.playingChanged.connect(self._on_playing)
        self.video.errorOccurred.connect(self.error)
        self._refresh_views()

    @staticmethod
    def _button(icon_name: str, tip: str, keys: str) -> QToolButton:
        """A transport button; the tooltip names its shortcut (kept in step with the actions)."""
        button = QToolButton()
        button.setObjectName("transport")
        set_icon(button, icon_name)
        button.setToolTip(f"{tip}  ({keys})")
        button.setAccessibleName(tip)
        return button

    @staticmethod
    def _segment(text: str, place: str, tip: str) -> QPushButton:
        button = QPushButton(text)
        button.setCheckable(True)
        button.setProperty("segment", place)
        button.setToolTip(tip)
        button.setMinimumWidth(96)
        return button

    def _on_playing(self, playing: bool) -> None:
        set_icon(self.play, "pause" if playing else "play")

    # ------------------------------------------------------------------- sources

    def set_sources(self, a: Path | None, b: Path | None, show: str | None = None) -> None:
        """Set the original (A) and moshed (B) videos; keeps the playhead when swapping B.

        A new ``show`` (for example the preview that just finished) leaves the partner view.
        """
        self.a, self.b = a, b
        if show is not None:
            self.partner_on = False
        target = show or self.current
        if target == "B" and b is None:
            target = "A"
        self._show(target, keep_position=show is None or show == self.current)

    def clear(self) -> None:
        """Forget every clip: back to the empty state (the loaded clip left the bin)."""
        self.a = self.b = self.partner = None
        self.partner_name = ""
        self.partner_on = False
        self.current = "A"
        self._has_clip = False
        self.video.unload()
        self.empty.set_preparing(None)
        self._refresh_views()
        self._sync_seekbar()
        self._refresh_clock()

    def set_partner(self, path: Path | None, name: str | None = None) -> None:
        """Set (or clear) the partner clip the Partner view switches to.

        ``name`` is what to call it in tooltips (the user's file, not the cached proxy).
        """
        changed = path != self.partner
        self.partner = path
        self.partner_name = name or (path.name if path else "")
        if path is None and self.partner_on:
            self.partner_on = False
            self._show(self.current, keep_position=True)
        elif changed and self.partner_on:
            self._show(self.current, keep_position=True)
        self._refresh_views()

    def show_view(self, which: str) -> None:
        """Show ``"A"`` (original), ``"B"`` (moshed) or ``"P"`` (partner) at the same position."""
        if which == "P":
            if self.partner is None:
                self._refresh_views()
                return
            self.partner_on = True
            self._show(self.current, keep_position=True)
            return
        if (which == "B" and self.b is None) or (which == "A" and self.a is None):
            self._refresh_views()
            return
        self.partner_on = False
        self._show(which, keep_position=True)

    def toggle_ab(self) -> None:
        """Switch between A and B at the same position (``B``).

        From the partner view it only returns to the main clip.
        """
        other = "B" if self.current == "A" else "A"
        self.show_view(self.current if self.partner_on else other)

    def toggle_partner(self) -> None:
        """Switch between the partner clip and the clip A/B was showing (``P``)."""
        self.show_view(self.current if self.partner_on else "P")

    def view(self) -> str:
        """What is on screen: ``"A"``, ``"B"`` or ``"P"`` (the partner clip)."""
        return "P" if self.partner_on else self.current

    def _show(self, which: str, *, keep_position: bool) -> None:
        path: Path | None
        if self.partner_on and self.partner is not None:
            path = self.partner
        else:
            self.partner_on = False
            path = self.b if which == "B" else self.a
        self.current = which
        self._refresh_views()
        if path is None:
            return
        start = self.video.position() if keep_position else 0.0
        paused = not self.video.is_playing()
        self.video.load(path, start=start, paused=paused)
        self.showing.emit(self.view())

    def _refresh_views(self) -> None:
        """Enable only the views that exist and check the one on screen.

        With no clip at all the empty state is shown and the transport is disabled; once a clip
        has been shown the player stays up while the next one is being prepared.
        """
        if self.a is not None or self.b is not None:
            self._has_clip = True
        self.stack.setCurrentIndex(1 if self._has_clip else 0)
        for widget in (self.back, self.play, self.forward, self.seekbar):
            widget.setEnabled(self._has_clip)
        self.original_btn.setEnabled(self.a is not None)
        self.moshed_btn.setEnabled(self.b is not None)
        self.partner_btn.setEnabled(self.partner is not None)
        self.partner_btn.setToolTip(
            f"Show the partner clip: {self.partner_name}  (P)"
            if self.partner
            else "No partner clip yet: pick one in the recipe's Partner clip box"
        )
        self.original_btn.setToolTip("Show the original clip  (B toggles Original / Moshed)")
        self.moshed_btn.setToolTip("Show the moshed preview  (B toggles Original / Moshed)")
        checked = {"A": self.original_btn, "B": self.moshed_btn, "P": self.partner_btn}[self.view()]
        checked.setChecked(True)

    # ----------------------------------------------------------------- seeking etc.

    def position(self) -> float:
        return self.video.position()

    def seek(self, seconds: float) -> None:
        self.video.seek(seconds)

    def _on_position(self, seconds: float) -> None:
        self._sync_seekbar()
        self._refresh_clock()
        self.positionChanged.emit(seconds)

    def _on_duration(self) -> None:
        """The clip's run time changed (A/B swap, new file): rescale the bar and the clock.

        libmpv reports the new duration and the new position in no fixed order, and a paused
        clip sends no further position events, so the bar must be recomputed here too.
        """
        self._sync_seekbar()
        self._refresh_clock()

    def _sync_seekbar(self) -> None:
        """Put the handle at ``position / duration`` of the clip that is loaded now."""
        duration = self.video.duration()
        if self._seeking or duration <= 0:
            return
        ratio = min(max(self.video.position() / duration, 0.0), 1.0)
        self.seekbar.blockSignals(True)
        self.seekbar.setValue(round(ratio * 1000))
        self.seekbar.blockSignals(False)

    def _seek_released(self) -> None:
        self._seeking = False
        self.video.seek(self.seekbar.value() / 1000 * self.video.duration())

    def _refresh_clock(self) -> None:
        position, duration = self.video.position(), self.video.duration()
        self.clock.setText(f"{timecode(position)} / {timecode(duration)}")
        fps = float(getattr(self.video, "fps", 25.0)) or 25.0
        self.frame_label.setText(f"frame {int(position * fps + 0.5)} / {round(duration * fps)}")

    def shutdown(self) -> None:
        self.video.shutdown()
