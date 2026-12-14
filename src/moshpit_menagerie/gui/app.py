"""The main window: media bin | player + timeline | recipe editor, jobs underneath.

How an edit becomes a picture
-----------------------------
Every change to the recipe (a slider, a region dragged on the timeline, a new step) restarts a
300 ms timer.  When it fires, the recipe is rendered on the 480p proxy in a background job
(``core/preview.py``: cached, so undoing an edit is instant) and the result appears as "B" next
to the unglitched proxy "A".  Older previews still running are cancelled: the latest edit wins.
"Render full" is always an explicit action and renders the original resolution.

The window never blocks: slow work is a job (see ``jobs.py``), problems go to the status line
and the job queue rather than into modal dialogs.
"""

from __future__ import annotations

import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QGuiApplication, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.core import cache, pipeline, preview, tools
from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.core.recipe import Recipe, RecipeError, Step
from moshpit_menagerie.core.runner import RunnerError
from moshpit_menagerie.gui.cache_exit import ExitPrompts, apply_exit, ask_exit
from moshpit_menagerie.gui.jobs import Job, JobContext, JobManager, JobState, JobTable
from moshpit_menagerie.gui.media_bin import MediaBin
from moshpit_menagerie.gui.mode_picker import ModePicker
from moshpit_menagerie.gui.mutate_view import MutateView
from moshpit_menagerie.gui.param_form import ParamForm
from moshpit_menagerie.gui.player import PlayerPanel
from moshpit_menagerie.gui.settings import SettingsWindow
from moshpit_menagerie.gui.sizing import initial_size, splitter_sizes
from moshpit_menagerie.gui.theme import Prefs
from moshpit_menagerie.gui.timeline import Timeline
from moshpit_menagerie.modes import random as rnd
from moshpit_menagerie.modes.base import ParamError, get_mode, param_specs
from moshpit_menagerie.modes.random.sampling import candidate_modes
from moshpit_menagerie.render.encode import CODECS

log = logging.getLogger("moshpit_menagerie.gui")
HANDLED = (ParamError, RecipeError, RunnerError, OSError, ValueError)


def regions_of(step: Step) -> list[tuple[float, float]]:
    """The step's regions as ``(start, end)`` tuples."""
    return [(float(a), float(b)) for a, b in step.params.get("regions", [])]


class MainWindow(QMainWindow):
    """See the module docstring."""

    DEBOUNCE_MS = 300

    def __init__(self, prefs: Prefs | None = None, jobs: JobManager | None = None) -> None:
        super().__init__()
        self.setWindowTitle("Moshpit Menagerie")
        self.resize(*initial_size(self._available_size()))
        self.prefs = prefs or Prefs()
        self.jobs = jobs or JobManager()
        self.exit_prompts = ExitPrompts()  # replaceable: tests and scripts avoid real dialogs

        # --- document state ---
        self.source: Path | None = None
        self.steps: list[Step] = []
        self.seed = 0
        self.codec = "h264"
        self.quality = 20
        self.duration = 0.0
        self.frame_count: int | None = None
        self.plain_video: Path | None = None
        self.preview_result: preview.PreviewResult | None = None
        self._types: dict[str, Any] = {"A": None, "B": None}
        self._partner_src: Path | None = None  # the clip the partner view is (being) prepared for
        self._partner_types: Any = None  # frame types of the prepared partner proxy
        self._gen = 0  # preview generation: results of older ones are ignored
        self.last_cli = ""  # the most recent "Copy as CLI command"

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(self.DEBOUNCE_MS)
        self._debounce.timeout.connect(self.request_preview)

        self._build_widgets()
        self._build_actions()
        self._build_status()
        self._connect()
        self.mutate_view: MutateView | None = None
        self.settings = SettingsWindow(self.prefs)
        self.settings.status.connect(self.set_status)
        self.settings.saved.connect(lambda: self.set_status("Settings saved.", "ok"))
        self.set_status("Ready. Drop a video into the media bin, or press Ctrl+O.")

    @staticmethod
    def _available_size() -> tuple[int, int]:
        """Usable area (logical px) of the screen the window will open on."""
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return 1500, 900
        area = screen.availableGeometry()
        return area.width(), area.height()

    # ================================================================== construction

    def _build_widgets(self) -> None:
        self.media = MediaBin(self.jobs, lambda: None)
        open_button = QPushButton("Open video...  (Ctrl+O)")
        open_button.clicked.connect(self.open_dialog)
        left = QWidget()
        left.setObjectName("panel")
        box = QVBoxLayout(left)
        title = QLabel("Media")
        title.setObjectName("title")
        box.addWidget(title)
        box.addWidget(self.media, 1)
        box.addWidget(open_button)

        self.player = PlayerPanel()
        self.timeline = Timeline()
        centre = QWidget()
        cbox = QVBoxLayout(centre)
        cbox.addWidget(self.player, 1)
        cbox.addWidget(self.timeline)

        self.picker = ModePicker()
        self.step_list = QListWidget()
        self.step_list.setMinimumHeight(220)  # about 8 rows; randomizers make 14-24 steps
        self.step_list.setAccessibleName("Recipe steps")
        up, down, remove = QPushButton("Up"), QPushButton("Down"), QPushButton("Remove")
        remove.setObjectName("danger")
        up.clicked.connect(lambda: self.move_step(-1))
        down.clicked.connect(lambda: self.move_step(1))
        remove.clicked.connect(self.remove_step)
        step_buttons = QHBoxLayout()
        for button in (up, down, remove):
            step_buttons.addWidget(button)
        self.form = ParamForm()

        self.seed_box = QSpinBox()
        self.seed_box.setRange(0, 2**31 - 1)
        self.seed_box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.seed_box.setToolTip(
            "Random seed: the same recipe and seed always give the same video."
        )
        reroll = QPushButton("New seed")
        reroll.clicked.connect(self.new_seed)
        self.codec_box = QComboBox()
        self.codec_box.addItems(CODECS)
        self.quality_box = QSpinBox()
        self.quality_box.setRange(0, 51)
        self.quality_box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.quality_box.setValue(self.quality)
        self.quality_box.setToolTip("Constant quality for the full render: lower is better.")
        self.partner_box = QComboBox()
        self.partner_box.setToolTip("Second clip used by the dice and by modes that need one.")
        self._refresh_partners()

        # One grid for every setting: a single label column and a single field column, so
        # Partner clip, Seed, Codec and Quality line up whatever the window or font size.
        settings = QGridLayout()
        settings.setHorizontalSpacing(10)
        settings.setVerticalSpacing(8)
        settings.setColumnStretch(1, 1)
        seed_row = QHBoxLayout()
        seed_row.addWidget(self.seed_box, 1)
        seed_row.addWidget(reroll)
        for row, label in enumerate(("Partner clip", "Seed", "Codec", "Quality")):
            settings.addWidget(QLabel(label), row, 0)
        settings.addWidget(self.partner_box, 0, 1)
        settings.addLayout(seed_row, 1, 1)
        settings.addWidget(self.codec_box, 2, 1)
        settings.addWidget(self.quality_box, 3, 1)

        self.render_button = QPushButton("Render full  (R)")
        self.render_button.setObjectName("primary")
        self.render_button.clicked.connect(self.render_full)
        copy_button = QPushButton("Copy as CLI command")
        copy_button.clicked.connect(self.copy_cli)
        reset_button = QPushButton("Reset parameters")
        reset_button.clicked.connect(self.form.reset)
        buttons = QHBoxLayout()
        buttons.addWidget(copy_button)
        buttons.addWidget(reset_button)

        # The editing part scrolls, so the panel can never demand more height than the window
        # has; the heading and the Render button stay in view.
        body = QWidget()
        body.setObjectName("panelBody")
        bbox = QVBoxLayout(body)
        bbox.setContentsMargins(0, 0, 6, 0)
        bbox.addWidget(self.picker)
        bbox.addWidget(QLabel("Steps (applied in order)"))
        bbox.addWidget(self.step_list)
        bbox.addLayout(step_buttons)
        bbox.addWidget(self.form)
        bbox.addLayout(settings)
        bbox.addLayout(buttons)
        bbox.addStretch(1)
        scroll = QScrollArea()
        scroll.setObjectName("panelScroll")
        scroll.viewport().setObjectName("panelViewport")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)

        right = QWidget()
        right.setObjectName("panel")
        right.setMinimumWidth(400)
        rbox = QVBoxLayout(right)
        heading = QLabel("Recipe")
        heading.setObjectName("title")
        rbox.addWidget(heading)
        rbox.addWidget(scroll, 1)
        rbox.addWidget(self.render_button)

        left.setMinimumWidth(240)
        left.setMaximumWidth(420)  # the bin never balloons when the window grows
        centre.setMinimumWidth(360)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        for index, (panel, stretch) in enumerate(((left, 1), (centre, 4), (right, 2))):
            splitter.addWidget(panel)
            splitter.setStretchFactor(index, stretch)
        splitter.setSizes(splitter_sizes(self.width()))
        self.splitter = splitter
        self.setCentralWidget(splitter)

        self.job_table = JobTable(self.jobs, lambda: self.prefs.reduce_motion)
        dock = QDockWidget("Jobs")
        dock.setWidget(self.job_table)
        dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable)
        dock.setMinimumHeight(120)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
        self.resizeDocks([dock], [170], Qt.Orientation.Vertical)

    def _build_status(self) -> None:
        self.status_label = QLabel()
        self.status_label.setObjectName("statusLabel")
        self.status_label.setAccessibleName("Status")
        self.statusBar().addWidget(self.status_label, 1)

    def _action(
        self,
        menu: Any,
        text: str,
        slot: Callable[[], None],
        keys: str = "",
        checkable: bool = False,
    ) -> QAction:
        action = QAction(text, self)
        action.setCheckable(checkable)
        if keys:
            action.setShortcut(QKeySequence(keys))
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        action.triggered.connect(slot)
        menu.addAction(action)
        self.addAction(action)  # shortcuts keep working even if the menu bar is hidden
        return action

    def _build_actions(self) -> None:
        bar = self.menuBar()
        file_menu = bar.addMenu("&File")
        self._action(file_menu, "&Open video...", self.open_dialog, "Ctrl+O")
        self._action(file_menu, "Open &recipe...", self.load_recipe_dialog, "Ctrl+Shift+O")
        self._action(file_menu, "&Save recipe...", self.save_recipe_dialog, "Ctrl+S")
        file_menu.addSeparator()
        self._action(file_menu, "&Quit", self._quit, "Ctrl+Q")

        play = bar.addMenu("&Playback")
        self._action(play, "Play / pause", self.player.video.toggle_pause, "Space")
        self._action(play, "Step back one frame", lambda: self.player.video.step(-1), "Left")
        self._action(play, "Step forward one frame", lambda: self.player.video.step(1), "Right")
        self._action(play, "Toggle A / B", self.player.toggle_ab, "B")
        self._action(play, "Show / hide &partner clip", self.player.toggle_partner, "P")

        recipe = bar.addMenu("&Recipe")
        self.render_action = self._action(recipe, "&Render full", self.render_full, "R")
        self.dice_action = self._action(
            recipe, "Roll the &dice", lambda: self.run_randomizer("dice"), "D"
        )
        self.mutate_action = self._action(recipe, "&Mutate...", self.open_mutate, "M")
        self._action(recipe, "&Copy as CLI command", self.copy_cli, "Ctrl+Shift+C")

        view = bar.addMenu("&View")
        group = QActionGroup(self)
        for name in ("loud", "calm"):
            action = self._action(
                view, f"{name.capitalize()} theme", self._theme_setter(name), "", True
            )
            action.setChecked(self.prefs.theme == name)
            group.addAction(action)
        self.motion_action = self._action(view, "Reduce motion", self._toggle_motion, "", True)
        self.motion_action.setChecked(self.prefs.reduce_motion)
        self._action(view, "&Settings...", self.show_settings, "Ctrl+,")

    def _connect(self) -> None:
        self.media.fileActivated.connect(self.load_source)
        self.media.message.connect(lambda m: self.set_status(m, "error"))
        self.media.filesAdded.connect(lambda _f: self._refresh_partners())
        self.picker.modeChosen.connect(self.add_step)
        self.picker.randomChosen.connect(self.run_randomizer)
        self.step_list.currentRowChanged.connect(self.select_step)
        self.partner_box.currentIndexChanged.connect(self._partner_chosen)
        self.form.changed.connect(self.on_params_changed)
        self.form.regionsEdited.connect(lambda regions: self.timeline.set_regions(regions))
        self.timeline.regionsChanged.connect(self.on_timeline_regions)
        self.timeline.seekRequested.connect(self.player.seek)
        self.player.positionChanged.connect(self.timeline.set_position)
        self.player.showing.connect(self._show_types)
        self.player.error.connect(lambda m: self.set_status(m, "error"))
        self.seed_box.valueChanged.connect(self._seed_edited)
        self.codec_box.currentTextChanged.connect(lambda c: setattr(self, "codec", c))
        self.quality_box.valueChanged.connect(lambda q: setattr(self, "quality", q))
        self.jobs.jobChanged.connect(self._job_changed)
        self.prefs.reduceMotionChanged.connect(self.motion_action.setChecked)

    # ====================================================================== helpers

    def set_status(self, text: str, kind: str = "info") -> None:
        """The persistent status line (``info``, ``ok``, ``busy`` or ``error``)."""
        self.status_label.setText(text)
        self.status_label.setProperty("kind", kind)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

    def _job_changed(self, job: Job) -> None:
        if job.state is JobState.FAILED and job.kind in (
            "render",
            "preview",
            "prepare",
            "partner",
            "random",
            "save",
        ):
            self.set_status(
                f"{job.title} failed: {job.error.splitlines()[0] if job.error else '?'}", "error"
            )

    def _quit(self) -> None:
        self.close()

    def _theme_setter(self, name: str) -> Callable[[], None]:
        def apply() -> None:
            self.prefs.set_theme(name)

        return apply

    def _toggle_motion(self) -> None:
        self.prefs.set_reduce_motion(self.motion_action.isChecked())

    def show_settings(self) -> None:
        self.settings.show()
        self.settings.raise_()

    def partner_path(self) -> str | None:
        data = self.partner_box.currentData()
        return str(data) if data else None

    # ================================================================= partner clip

    @staticmethod
    def _file_params(mode_name: str) -> list[str]:
        """Names of the parameters of ``mode_name`` that take a media file (its partner clip)."""
        return [sp.name for sp in param_specs(get_mode(mode_name).Params) if sp.is_file]

    def _fill_partner(self, mode_name: str, params: dict[str, Any]) -> bool:
        """Put the Partner clip box's selection into the empty file parameters of a step."""
        partner = self.partner_path()
        changed = False
        for name in self._file_params(mode_name):
            if partner and not params.get(name):
                params[name] = partner
                changed = True
        return changed

    def _partner_chosen(self) -> None:
        """The Partner clip box changed: a selected step that still lacks its partner gets it."""
        row = self.step_list.currentRow()
        if 0 <= row < len(self.steps):
            step = self.steps[row]
            if self._fill_partner(step.mode, step.params):
                self.select_step(row)  # redraws the form with the new path
                self.schedule_preview()
                return
        self.update_partner_view()

    def effective_partner(self) -> Path | None:
        """The partner clip to show: the selected step's own file parameter, else the box.

        Saved motion fields (``.npz``) are not videos and are skipped.
        """
        row = self.step_list.currentRow()
        if 0 <= row < len(self.steps):
            step = self.steps[row]
            for name in self._file_params(step.mode):
                path = Path(str(step.params.get(name) or "")).expanduser()
                if str(path) not in ("", ".") and path.suffix != ".npz" and path.is_file():
                    return path.resolve()
        chosen = self.partner_path()
        return Path(chosen).resolve() if chosen else None

    def update_partner_view(self) -> None:
        """Prepare the partner's 480p proxy (a job) and hand it to the viewer."""
        partner = self.effective_partner()
        if partner == self._partner_src:
            return
        self._partner_src = partner
        self._partner_types = None
        self.player.set_partner(None)
        if partner is None:
            return

        def work(ctx: JobContext) -> dict[str, Any]:
            mp4, m4v = preview.plain_preview(
                partner, on_progress=ctx.on_progress, cancel=ctx.cancel
            )
            return {"mp4": mp4, "types": preview.frame_types(m4v)}

        self.jobs.submit(
            f"Prepare partner {partner.name}",
            work,
            kind="partner",
            on_done=lambda j: self._partner_prepared(partner, j),
            cancel_same_kind=True,
        )

    def _partner_prepared(self, partner: Path, job: Job) -> None:
        if job.state is not JobState.DONE or partner != self._partner_src:
            return
        self._partner_types = job.result["types"]
        self.player.set_partner(job.result["mp4"])
        self.set_status(f"Partner clip {partner.name} is ready: use “Show partner clip” (P).", "ok")

    def _refresh_partners(self) -> None:
        current = self.partner_box.currentData()
        self.partner_box.blockSignals(True)  # rebuilding the list is not a choice by the user
        self.partner_box.clear()
        self.partner_box.addItem("(none)", "")
        for path in self.media.paths():
            self.partner_box.addItem(path.name, str(path))
        index = self.partner_box.findData(current)
        self.partner_box.setCurrentIndex(max(index, 0))
        self.partner_box.blockSignals(False)

    def default_output(self) -> Path:
        """``<clip folder>/moshpit-out/<clip>-<modes>-s<seed>.mp4`` (numbered if it exists)."""
        assert self.source is not None
        modes = "+".join(dict.fromkeys(s.mode for s in self.steps))[:40] or "plain"
        suffix = ".mkv" if self.codec == "ffv1" else ".mp4"
        base = self.source.parent / "moshpit-out" / f"{self.source.stem}-{modes}-s{self.seed}"
        path, n = base.with_suffix(suffix), 2
        while path.exists():
            path, n = base.with_name(f"{base.name}-{n}").with_suffix(suffix), n + 1
        return path

    def current_recipe(self, *, fast: bool) -> Recipe:
        """The recipe being edited (``fast`` = quick input fingerprint instead of a full hash)."""
        assert self.source is not None
        steps = [Step(s.mode, dict(s.params)) for s in self.steps]
        if fast:
            return preview.quick_recipe(
                self.source, steps, self.seed, codec=self.codec, quality=self.quality
            )
        return pipeline.make_recipe(
            self.source, steps, self.seed, codec=self.codec, quality=self.quality
        )

    # ================================================================== loading clips

    def open_dialog(self) -> None:
        names, _ = QFileDialog.getOpenFileNames(self, "Open video", str(Path.home()), "Video (*)")
        for name in names:
            self.open_file(Path(name))

    def open_file(self, path: Path) -> None:
        """Add ``path`` to the media bin and make it the current clip."""
        self.media.add_file(path)
        self.load_source(path.expanduser().resolve())

    def load_source(self, path: Path) -> None:
        """Make ``path`` the current clip: prepare its proxy (job), then show it."""
        path = Path(path)
        self.source = path
        self.preview_result = None
        self._types = {"A": None, "B": None}
        self.plain_video = None
        self.player.set_sources(None, None)
        self.timeline.set_frames(self.timeline.types[:0], 0.0)
        self.set_status(f"Preparing {path.name} (proxy)...", "busy")

        def work(ctx: JobContext) -> dict[str, Any]:
            mp4, m4v = preview.plain_preview(path, on_progress=ctx.on_progress, cancel=ctx.cancel)
            info = probe(mp4)
            return {
                "mp4": mp4,
                "types": preview.frame_types(m4v),
                "duration": info.duration,
                "frames": round(info.duration * float(info.fps)),
            }

        self.jobs.submit(
            f"Prepare {path.name}",
            work,
            kind="prepare",
            on_done=lambda j: self._prepared(path, j),
            cancel_same_kind=True,
        )

    def _prepared(self, path: Path, job: Job) -> None:
        if job.state is not JobState.DONE or path != self.source:
            return
        info = job.result
        self.plain_video, self.duration, self.frame_count = (
            info["mp4"],
            info["duration"],
            info["frames"],
        )
        self._types["A"] = info["types"]
        self.player.set_sources(self.plain_video, None, show="A")
        self._show_types("A")
        self.set_status(
            f"{path.name} is ready ({self.duration:.1f} s, {self.frame_count} frames).", "ok"
        )
        self.media.refresh(path)  # the badges now read proxy ✓
        if self.steps:
            self.schedule_preview()

    # ================================================================ editing steps

    def add_step(self, mode_name: str) -> None:
        """Append a step with default parameters and select it."""
        params = get_mode(mode_name).Params().to_dict()
        self._fill_partner(mode_name, params)
        self.steps.append(Step(mode_name, params))
        self._refresh_steps(len(self.steps) - 1)
        self.schedule_preview()

    def remove_step(self) -> None:
        row = self.step_list.currentRow()
        if row < 0:
            return
        del self.steps[row]
        self._refresh_steps(min(row, len(self.steps) - 1))
        self.schedule_preview()

    def move_step(self, delta: int) -> None:
        row = self.step_list.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < len(self.steps):
            return
        self.steps[row], self.steps[target] = self.steps[target], self.steps[row]
        self._refresh_steps(target)
        self.schedule_preview()

    def _refresh_steps(self, select: int | None = None) -> None:
        self.step_list.blockSignals(True)
        self.step_list.clear()
        for i, step in enumerate(self.steps, start=1):
            self.step_list.addItem(f"{i}. {step.mode}")
        self.step_list.blockSignals(False)
        if select is not None and 0 <= select < len(self.steps):
            self.step_list.setCurrentRow(select)
            self.select_step(select)
        else:
            self.select_step(-1)

    def select_step(self, row: int) -> None:
        if not 0 <= row < len(self.steps):
            self.form.show_empty()
            self.timeline.set_regions([])
            self.update_partner_view()
            return
        step = self.steps[row]
        self.form.set_mode(step.mode, step.params)
        self.timeline.set_regions(regions_of(step))
        self.update_partner_view()

    def on_params_changed(self) -> None:
        row = self.step_list.currentRow()
        if 0 <= row < len(self.steps):
            self.steps[row].params = self.form.values()
            self.timeline.set_regions(regions_of(self.steps[row]))
            self.update_partner_view()
            self.schedule_preview()

    def on_timeline_regions(self, regions: list[tuple[float, float]]) -> None:
        if self.step_list.currentRow() < 0:
            self.timeline.set_regions([])
            self.set_status(
                "Add a step first, then drag on the timeline to limit it to a region.", "info"
            )
            return
        self.form.set_regions([[round(a, 2), round(b, 2)] for a, b in regions])

    def new_seed(self) -> None:
        self.seed_box.setValue(int.from_bytes(os.urandom(3), "big"))

    def _seed_edited(self, value: int) -> None:
        self.seed = value
        self.schedule_preview()

    # ===================================================================== previews

    def schedule_preview(self) -> None:
        """(Re)start the 300 ms debounce; the preview renders when edits pause."""
        self._debounce.start()

    def request_preview(self) -> None:
        """Render the current recipe on the proxy in a background job (latest edit wins)."""
        if self.source is None or self.plain_video is None:
            return
        if not self.steps:
            self.preview_result = None
            self._types["B"] = None
            self.player.set_sources(self.plain_video, None, show="A")
            self.set_status("No steps yet: showing the original.", "info")
            return
        try:
            recipe = self.current_recipe(fast=True)
        except HANDLED as exc:
            self.set_status(f"Cannot preview: {exc}", "error")
            return
        self._gen += 1
        gen = self._gen
        self.set_status("Rendering preview...", "busy")

        def work(ctx: JobContext) -> preview.PreviewResult:
            return preview.render_preview(recipe, on_progress=ctx.on_progress, cancel=ctx.cancel)

        self.jobs.submit(
            "Preview",
            work,
            kind="preview",
            expected_frames=self.frame_count,
            on_done=lambda j: self._preview_done(j, gen),
            cancel_same_kind=True,
        )

    def _preview_done(self, job: Job, generation: int) -> None:
        if generation != self._gen or job.state is JobState.CANCELLED:
            return  # superseded by a newer edit
        if job.state is not JobState.DONE:
            return  # the failure is already in the status line via _job_changed
        result: preview.PreviewResult = job.result
        self.preview_result = result
        self._types["B"] = preview.frame_types(result.m4v) if result.m4v else None
        self.player.set_sources(self.plain_video, result.video, show="B")
        self._show_types(self.player.view())
        how = "cached" if result.cached else f"{result.seconds:.1f} s"
        self.set_status(f"Preview ready ({how}). Press B to compare with the original.", "ok")

    def _show_types(self, which: str) -> None:
        """Show the frame structure of whichever video is on screen."""
        types = self._partner_types if which == "P" else self._types.get(which)
        if types is None:
            types = self._types.get("A")
        if types is not None:
            self.timeline.set_frames(types, self.player.video.duration() or self.duration)
        self.timeline.setToolTip(
            self.timeline.toolTip().split("\n\n")[0] + f"\n\nShowing: {self.timeline.summary()}"
        )

    # ================================================================= randomizers

    def usable_categories(self) -> tuple[str, ...]:
        """Mode families that can actually run here: vector and transfer need ffglitch's ffedit."""
        if tools.find_tool("ffedit") is not None:
            return ("classic", "vector", "transfer")
        return ("classic",)

    def run_randomizer(self, key: str) -> None:
        """Replace the recipe with a random one (computed in a job; hashing can take a moment).

        Every roll uses a fresh seed, which becomes the recipe's seed and shows in the Seed box,
        so a roll you like can be reproduced by typing its seed back in.
        """
        if key == "mutate":
            self.open_mutate()
            return
        if self.source is None or self.duration <= 0:
            self.set_status("Open a clip first (and wait for it to be prepared).", "error")
            return
        source, duration, partner, seed = (
            self.source,
            self.duration,
            self.partner_path(),
            int.from_bytes(os.urandom(3), "big"),
        )
        makers: dict[str, Callable[[], Recipe]] = {
            "dice": lambda: rnd.chaos_dice(
                source,
                seed,
                partner=partner,
                duration=duration,
                regions=True,
                categories=categories,
            ),
            "markov": lambda: rnd.markov_schedule(
                source, seed, duration=duration, partner=partner, modes=markov_modes
            ),
            "logistic": lambda: rnd.logistic_chaos(
                source, seed, duration=duration, partner=partner
            ),
            "predator_prey": lambda: rnd.predator_prey(
                source, seed, duration=duration, partner=partner
            ),
        }
        categories = self.usable_categories()
        markov_modes = [m.name for m in candidate_modes(categories, partner)]
        note = "" if len(categories) > 1 else " (classic modes only: ffglitch not found)"
        self.set_status(f"Rolling...{note}", "busy")
        self.jobs.submit(
            f"Random: {key}",
            lambda ctx: makers[key](),
            kind="random",
            on_done=lambda j: self._rolled(j, seed),
        )

    def _rolled(self, job: Job, seed: int) -> None:
        if job.state is JobState.DONE:
            self.apply_recipe(job.result)
            self.set_status(f"Rolled a recipe with {len(self.steps)} step(s) (seed {seed}).", "ok")

    # =================================================================== recipes/IO

    def apply_recipe(self, recipe: Recipe) -> None:
        """Make ``recipe`` the current document (and load its clip if it is a different one)."""
        self.steps = [Step(s.mode, dict(s.params)) for s in recipe.steps]
        self.seed, self.codec, self.quality = recipe.seed, recipe.codec, recipe.quality
        for box, value in ((self.seed_box, self.seed), (self.quality_box, self.quality)):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self.codec_box.blockSignals(True)
        self.codec_box.setCurrentText(self.codec)
        self.codec_box.blockSignals(False)
        self._refresh_steps(0 if self.steps else None)
        source = Path(recipe.main_input().path) if recipe.inputs else None
        if source is not None and source != self.source and source.is_file():
            self.media.add_file(source)
            self.load_source(source)  # the preview follows once the proxy is ready
        else:
            self.schedule_preview()

    def save_recipe_dialog(self) -> None:
        if self.source is None or not self.steps:
            self.set_status("Nothing to save yet: open a clip and add a step.", "error")
            return
        start = str(self.source.parent / f"{self.source.stem}.recipe.toml")
        name, _ = QFileDialog.getSaveFileName(self, "Save recipe", start, "Recipe (*.toml)")
        if name:
            self.save_recipe(Path(name))

    def save_recipe(self, path: Path) -> None:
        """Write the recipe (with full input hashes) in a job."""

        def work(ctx: JobContext) -> Path:
            self.current_recipe(fast=False).save(path)
            return path

        def done(job: Job) -> None:
            if job.state is JobState.DONE:
                self.set_status(f"Saved {path}", "ok")

        self.set_status(f"Saving {path.name}...", "busy")
        self.jobs.submit(f"Save {path.name}", work, kind="save", on_done=done)

    def load_recipe_dialog(self) -> None:
        name, _ = QFileDialog.getOpenFileName(
            self, "Open recipe", str(Path.home()), "Recipe (*.toml)"
        )
        if name:
            self.load_recipe(Path(name))

    def load_recipe(self, path: Path) -> None:
        try:
            recipe = Recipe.load(path)
        except (RecipeError, OSError) as exc:
            self.set_status(f"Could not open {path.name}: {exc}", "error")
            return
        self.apply_recipe(recipe)
        self.set_status(f"Loaded {path.name} ({len(recipe.steps)} steps).", "ok")

    def copy_cli(self) -> None:
        """Put the equivalent ``moshpit-menagerie`` command on the clipboard."""
        if self.source is None or not self.steps:
            self.set_status("Nothing to copy yet: open a clip and add a step.", "error")
            return
        try:
            recipe, out = self.current_recipe(fast=True), self.default_output()
            recipe_file = None
            if len(recipe.steps) != 1:  # several steps need the recipe file
                recipe_file = out.with_name(out.stem + ".recipe.toml")
                recipe_file.parent.mkdir(parents=True, exist_ok=True)
                recipe.save(recipe_file)
            command = pipeline.recipe_to_cli(recipe, out, recipe_file)
        except HANDLED as exc:
            self.set_status(f"Cannot build the command: {exc}", "error")
            return
        QGuiApplication.clipboard().setText(command)
        self.last_cli = command
        self.set_status(f"Copied: {command}", "ok")

    # ==================================================================== full render

    def render_full(self) -> None:
        """Render at full quality in a job (never automatic: R or the button)."""
        if self.source is None or not self.steps:
            self.set_status("Nothing to render yet: open a clip and add a step.", "error")
            return
        out = self.default_output()

        def work(ctx: JobContext) -> pipeline.RenderResult:
            recipe = self.current_recipe(fast=False)
            return pipeline.execute(recipe, out, on_progress=ctx.on_progress, cancel=ctx.cancel)

        def done(job: Job) -> None:
            if job.state is JobState.DONE:
                self.set_status(f"Rendered {out}", "ok")

        self.set_status(f"Rendering {out.name}...", "busy")
        self.jobs.submit(
            f"Render {out.name}",
            work,
            kind="render",
            expected_frames=self.frame_count,
            output_dir=out.parent,
            on_done=done,
        )

    # ====================================================================== mutate

    def open_mutate(self) -> None:
        """Open the Mutate view with the current recipe as parent."""
        if self.source is None or not self.steps:
            self.set_status("Add at least one step first (or roll the dice with D).", "error")
            return
        try:
            parent = self.current_recipe(fast=True)
        except HANDLED as exc:
            self.set_status(f"Cannot mutate: {exc}", "error")
            return
        if self.mutate_view is None:
            self.mutate_view = MutateView(
                self.jobs, self.prefs, lambda: None, self.usable_categories
            )
            self.mutate_view.adopted.connect(self.apply_recipe)
            self.mutate_view.status.connect(self.set_status)
        self.mutate_view.show()
        self.mutate_view.raise_()
        self.mutate_view.start(parent)

    # ====================================================================== closing

    def work_done(self) -> tuple[str, ...]:
        """What has been done in this session, for the exit confirmation (empty: nothing yet)."""
        finished = [j for j in self.jobs.jobs if j.state is JobState.DONE]
        counts = {
            "preview": ("preview", "previews"),
            "render": ("render", "renders"),
            "mutant": ("mutant preview", "mutant previews"),
            "save": ("saved file", "saved files"),
        }
        parts: list[str] = []
        for kind, (one, many) in counts.items():
            n = sum(1 for j in finished if j.kind == kind)
            if n:
                parts.append(f"{n} {one if n == 1 else many}")
        if self.steps:
            parts.append(f"{len(self.steps)} recipe step{'s' if len(self.steps) != 1 else ''}")
        return tuple(parts)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt API)
        answer = ask_exit(self, self.exit_prompts, len(self.jobs.active()), self.work_done())
        if answer is None:
            event.ignore()  # the user wants to keep working: stay open
            return
        self.jobs.shutdown()
        self.player.shutdown()
        if self.mutate_view is not None:
            self.mutate_view.close()
        self.settings.close()
        summary = apply_exit(answer)  # after the jobs and mpv let go
        if summary:
            log.info(summary)
        super().closeEvent(event)


def _trim_cache_at_start(window: MainWindow) -> None:
    """With the ``prune`` policy, trim the cache before any job can be using it."""
    try:
        config = cfg.load_config()
        if config.cache_policy != "prune":
            return
        result = cache.apply_policy(config)
    except (cfg.ConfigError, OSError) as exc:
        log.warning("Cache trim skipped: %s", exc)
        return
    if result is not None and result.removed:
        window.set_status(
            f"Trimmed the cache: freed {cache.human_size(result.freed)} "
            f"({cache.human_size(result.remaining)} left)."
        )


def main(argv: list[str] | None = None) -> int:
    """Entry point of ``moshpit-menagerie-gui``: ``moshpit-menagerie-gui [VIDEO ...]``."""
    args = list(sys.argv if argv is None else argv)
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" and "QT_QPA_PLATFORM" not in os.environ:
        os.environ["QT_QPA_PLATFORM"] = "xcb"  # mpv embeds by window id, which needs X11/XWayland
    app = QApplication.instance() or QApplication(args)
    assert isinstance(app, QApplication)
    app.setApplicationName("Moshpit Menagerie")
    app.setDesktopFileName("moshpit-menagerie")  # matches packaging/moshpit-menagerie.desktop
    app.setWindowIcon(QIcon.fromTheme("moshpit-menagerie"))  # empty (harmless) if not installed
    prefs = Prefs()
    prefs.set_theme(prefs.theme, save=False)
    window = MainWindow(prefs)
    window.show()
    _trim_cache_at_start(window)
    for name in args[1:]:
        if Path(name).is_file():
            window.open_file(Path(name))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
