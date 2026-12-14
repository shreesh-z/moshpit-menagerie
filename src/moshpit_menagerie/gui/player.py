"""Video playback: an embedded libmpv widget, plus the transport bar with the A/B toggle.

The viewer can also show the partner clip (the second video that modes such as ``cross_mosh`` or
``transfer`` borrow from) through the "Show partner clip" button, so the user sees both inputs.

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
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.core.probe import probe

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

    def shutdown(self) -> None: ...


class NullVideo(BaseVideo):
    """A stand-in that tracks position and duration without drawing video."""

    def __init__(self, reason: str = "") -> None:
        super().__init__()
        self.reason = reason
        self.setMinimumSize(320, 180)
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
        painter.fillRect(self.rect(), QColor("#000000"))
        painter.setPen(QColor("#c9d1d9"))
        name = self._path.name if self._path else "no clip"
        note = f"Video preview unavailable: {self.reason}" if self.reason else ""
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, f"{name}\n{note}")
        painter.end()


class MpvVideo(BaseVideo):
    """libmpv embedded through ``wid`` (created lazily, once the window exists)."""

    def __init__(self, loop: bool = False) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setMinimumSize(320, 180)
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


class PlayerPanel(QWidget):
    """Video + transport bar + A/B toggle (original proxy vs. moshed preview)."""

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

        self.back = self._button("⏮", "Step back one frame (←)")
        self.play = self._button("▶", "Play / pause (Space)")
        self.forward = self._button("⏭", "Step forward one frame (→)")
        self.ab = QToolButton()
        self.ab.setCheckable(True)
        self.ab.setMinimumWidth(190)
        self.ab.setToolTip("Toggle between the original (A) and the moshed preview (B)  (Tab)")
        self.partner_btn = QToolButton()
        self.partner_btn.setCheckable(True)
        self.partner_btn.setMinimumWidth(190)
        self.partner_btn.setEnabled(False)
        self.partner_btn.setText("Show partner clip")
        self.partner_btn.setToolTip(
            "Look at the partner clip (the second video the mode borrows from)  (P)"
        )
        self.caption = QLabel("")
        self.caption.setObjectName("playerCaption")
        self.seekbar = QSlider(Qt.Orientation.Horizontal)
        self.seekbar.setRange(0, 1000)
        self.seekbar.setMinimumHeight(32)
        self.clock = QLabel("00:00.00 / 00:00.00")
        self.clock.setMinimumWidth(170)

        bar = QHBoxLayout()
        for widget in (self.back, self.play, self.forward):
            bar.addWidget(widget)
        bar.addWidget(self.seekbar, 1)
        bar.addWidget(self.clock)
        bar.addWidget(self.ab)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame, 1)
        layout.addLayout(bar)
        which = QHBoxLayout()  # what is on screen, and the partner toggle
        which.addWidget(self.caption, 1)
        which.addWidget(self.partner_btn)
        layout.addLayout(which)

        self.a: Path | None = None
        self.b: Path | None = None
        self.partner: Path | None = None
        self.partner_on = False
        self.current = "A"
        self._seeking = False
        self.back.clicked.connect(lambda: self.video.step(-1))
        self.forward.clicked.connect(lambda: self.video.step(1))
        self.play.clicked.connect(self.video.toggle_pause)
        self.ab.clicked.connect(self.toggle_ab)
        self.partner_btn.clicked.connect(self.toggle_partner)
        self.seekbar.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.seekbar.sliderReleased.connect(self._seek_released)
        self.video.positionChanged.connect(self._on_position)
        self.video.durationChanged.connect(lambda _d: self._on_duration())
        self.video.playingChanged.connect(lambda p: self.play.setText("⏸" if p else "▶"))
        self.video.errorOccurred.connect(self.error)
        self._refresh_ab()

    @staticmethod
    def _button(text: str, tip: str) -> QToolButton:
        button = QToolButton()
        button.setText(text)
        button.setToolTip(tip)
        button.setMinimumSize(48, 48)
        return button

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

    def set_partner(self, path: Path | None) -> None:
        """Set (or clear) the partner clip the "Show partner clip" button switches to."""
        changed = path != self.partner
        self.partner = path
        if path is None and self.partner_on:
            self.partner_on = False
            self._show(self.current, keep_position=True)
        elif changed and self.partner_on:
            self._show(self.current, keep_position=True)
        self._refresh_ab()

    def toggle_ab(self) -> None:
        """Switch between A and B at the same position.

        From the partner view it only returns to the main clip (the one the button names).
        """
        other = "B" if self.current == "A" else "A"
        want = self.current if self.partner_on else other
        if (want == "B" and self.b is None) or (want == "A" and self.a is None):
            self._refresh_ab()
            return
        self.partner_on = False
        self._show(want, keep_position=True)

    def toggle_partner(self) -> None:
        """Switch between the partner clip and the clip A/B was showing."""
        if self.partner is None:
            self._refresh_ab()
            return
        self.partner_on = not self.partner_on
        self._show(self.current, keep_position=True)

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
        self._refresh_ab()
        if path is None:
            return
        start = self.video.position() if keep_position else 0.0
        paused = not self.video.is_playing()
        self.video.load(path, start=start, paused=paused)
        self.showing.emit(self.view())

    def _refresh_ab(self) -> None:
        on_b = self.current == "B"
        self.ab.setChecked(on_b and not self.partner_on)
        self.ab.setText("B  moshed" if on_b else "A  original")
        self.ab.setEnabled(self.a is not None or self.b is not None)
        self.partner_btn.setEnabled(self.partner is not None)
        self.partner_btn.setChecked(self.partner_on)
        self.partner_btn.setText("Show main clip" if self.partner_on else "Show partner clip")
        if self.partner_on and self.partner is not None:
            self.caption.setText(f"Partner clip: {self.partner.name}")
        else:
            self.caption.setText("Moshed preview (B)" if on_b else "Original (A)")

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
        self.clock.setText(f"{timecode(self.video.position())} / {timecode(self.video.duration())}")

    def shutdown(self) -> None:
        self.video.shutdown()
