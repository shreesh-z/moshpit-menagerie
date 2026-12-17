"""The main window: media bin | player + timeline | recipe editor, jobs underneath.

How an edit becomes a picture
-----------------------------
Every change to the recipe (a slider, a region dragged on the timeline, a new step) restarts a
300 ms timer.  When it fires, the recipe is rendered on the 480p proxy in a background job
(``core/preview.py``: cached, so undoing an edit is instant) and the result appears as "B" next
to the unglitched proxy "A".  Older previews still running are cancelled: the latest edit wins.
"Export" is always an explicit action and renders the original resolution.

The window never blocks: slow work is a job (see ``jobs.py``), problems go to the status line
and the job queue rather than into modal dialogs.
"""

from __future__ import annotations

import copy
import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QShowEvent,
    QUndoStack,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.core import cache, hw, pipeline, preview, tools
from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core.probe import probe
from moshpit_menagerie.core.recipe import Recipe, RecipeError, Step
from moshpit_menagerie.core.runner import RunnerError
from moshpit_menagerie.gui.cache_exit import ExitPrompts, apply_exit, ask_exit
from moshpit_menagerie.gui.gallery_seed import GallerySeeder
from moshpit_menagerie.gui.help_windows import (
    DOCS_URL,
    AboutWindow,
    DiagnosticsWindow,
    ShortcutsWindow,
    diagnostics_report,
)
from moshpit_menagerie.gui.icons import refresh_icons, set_icon
from moshpit_menagerie.gui.jobs import (
    BACKGROUND_KINDS,
    Job,
    JobContext,
    JobManager,
    JobsPanel,
    JobState,
)
from moshpit_menagerie.gui.key_guard import SingleKeyGuard
from moshpit_menagerie.gui.log_panel import LogPanel
from moshpit_menagerie.gui.media_bin import MediaBin
from moshpit_menagerie.gui.mode_picker import ModePicker
from moshpit_menagerie.gui.mutate_view import MutateView
from moshpit_menagerie.gui.naming import display_name, region_count, step_summary
from moshpit_menagerie.gui.output_section import OutputSection
from moshpit_menagerie.gui.param_form import ParamForm
from moshpit_menagerie.gui.partner_picker import PartnerPicker
from moshpit_menagerie.gui.player import PlayerPanel
from moshpit_menagerie.gui.settings import PAGES, SettingsWindow
from moshpit_menagerie.gui.sizing import initial_size, splitter_sizes
from moshpit_menagerie.gui.splitter import ThinSplitter
from moshpit_menagerie.gui.status_widgets import JobsIndicator, ToolIndicator, gpu_label
from moshpit_menagerie.gui.step_list import StepList, StepRow
from moshpit_menagerie.gui.theme import PALETTES, SPACE_M, SPACE_S, Prefs
from moshpit_menagerie.gui.timeline import Timeline
from moshpit_menagerie.gui.ui_state import UiState
from moshpit_menagerie.gui.undo import RecipeState, StateCommand, changed_keys
from moshpit_menagerie.gui.welcome import WelcomeWindow, should_show_on_start
from moshpit_menagerie.modes import random as rnd
from moshpit_menagerie.modes.base import ParamError, get_mode, param_specs
from moshpit_menagerie.modes.random.sampling import candidate_modes

log = logging.getLogger("moshpit_menagerie.gui")
HANDLED = (ParamError, RecipeError, RunnerError, OSError, ValueError)


def regions_of(step: Step) -> list[tuple[float, float]]:
    """The step's regions as ``(start, end)`` tuples."""
    return [(float(a), float(b)) for a, b in step.params.get("regions", [])]


class MainWindow(QMainWindow):
    """See the module docstring."""

    DEBOUNCE_MS = 300
    STATUS_REVERT_MS = 6000

    def __init__(
        self,
        prefs: Prefs | None = None,
        jobs: JobManager | None = None,
        ui_state: UiState | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle("Moshpit Menagerie")
        self.resize(*initial_size(self._available_size()))
        self.ui_state = ui_state or UiState()
        self.prefs = prefs or Prefs()
        self.jobs = jobs or JobManager()
        self.exit_prompts = ExitPrompts()  # replaceable: tests and scripts avoid real dialogs

        # --- document state ---
        self.source: Path | None = None
        self.steps: list[Step] = []
        self.seed = 0
        self.codec = "h264"
        self.quality = 20
        self._watching_screen = False
        self.recipe_path: Path | None = None  # the recipe file being edited (None: unsaved)
        self.undo_stack = QUndoStack(self)
        self._committed = RecipeState()  # the last state the undo stack knows about
        self._restoring = False  # True while an undo/redo is putting a state back
        self._help_windows: dict[str, Any] = {}
        self.gallery_seeder = GallerySeeder(self.jobs)  # renders the examples once asked to
        self.output_override: Path | None = None  # set by "Change..."; else default_output()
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
        self._refresh_step_controls()  # no steps yet: show the hint, not an empty box
        self.mutate_view: MutateView | None = None
        self.settings = SettingsWindow(self.prefs)
        self.settings.status.connect(self.set_status)
        self.settings.saved.connect(lambda: self.set_status("Settings saved.", "ok"))
        self.settings.saved.connect(self.refresh_indicators)
        self.set_status("Ready. Drop a video into the media bin, or press Ctrl+O.")
        self.refresh_indicators()
        self.key_guard = SingleKeyGuard(self)  # typing in a field never triggers a shortcut
        self.key_guard.install()
        self.undo_stack.cleanChanged.connect(self._clean_changed)
        self._committed = self._snapshot()
        self._update_title()
        self.restore_ui_state()
        # Start with focus on the window itself, not on the first list (which would open with
        # a focus ring that looks like an error); Tab moves into the controls.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setFocus()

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
        self.left_box = QVBoxLayout(left)
        self.left_box.setContentsMargins(0, 0, 0, 0)
        bin_part = QWidget()
        bin_part.setObjectName("panel")
        box = QVBoxLayout(bin_part)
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

        self.picker = ModePicker(lambda: self.usable_categories())
        self.step_list = StepList()
        self.steps_label = QLabel("EFFECTS")
        self.steps_label.setObjectName("section")
        self.step_hint = QLabel("No effects yet. Add a mosh effect, or roll the dice (D).")
        self.step_hint.setObjectName("hint")
        self.step_hint.setWordWrap(True)
        self.up_button = self._icon_button("arrow-up", "Move the step up")
        self.down_button = self._icon_button("arrow-down", "Move the step down")
        self.duplicate_button = self._icon_button("copy", "Duplicate the step")
        self.remove_button = self._icon_button("trash-2", "Remove the step  (Delete)")
        self.up_button.clicked.connect(lambda: self.move_step(-1))
        self.down_button.clicked.connect(lambda: self.move_step(1))
        self.duplicate_button.clicked.connect(self.duplicate_step)
        self.remove_button.clicked.connect(self.remove_step)
        steps_head = QHBoxLayout()
        steps_head.addWidget(self.steps_label, 1)
        for button in (self.up_button, self.down_button, self.duplicate_button, self.remove_button):
            steps_head.addWidget(button)
        self.form = ParamForm()

        self.partner_picker = PartnerPicker()
        self.partner_box = self.partner_picker.combo
        self.output = OutputSection()
        self.seed_box = self.output.seed_box
        self.codec_box = self.output.codec_box
        self.quality_box = self.output.quality_box
        self.quality_box.setValue(self.quality)
        self.output.dice_button.clicked.connect(self.new_seed)
        self.output.change_button.clicked.connect(self.choose_output)
        self._refresh_partners()

        self.render_button = QPushButton("Export  (R)")
        self.render_button.setObjectName("primary")
        self.render_button.setToolTip(
            "Write the finished video, at the original resolution, to a file.\n"
            "The preview you see is already rendered; this does not re-render it."
        )
        self.render_button.clicked.connect(self.render_full)
        self.output_name = QLabel("")
        self.output_name.setObjectName("caption")
        self.output_name.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # The recipe (partner clip, effects, parameters) scrolls as ONE region and gets all the
        # spare height; the small Output section and the Export button stay pinned below it.
        body = QWidget()
        body.setObjectName("panelBody")
        bbox = QVBoxLayout(body)
        bbox.setContentsMargins(0, 0, SPACE_S, 0)
        bbox.setSpacing(SPACE_M)
        bbox.addWidget(self.partner_picker)
        bbox.addWidget(self.picker)
        bbox.addLayout(steps_head)
        bbox.addWidget(self.step_list)
        bbox.addWidget(self.step_hint)
        bbox.addWidget(self.form)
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
        heading = QLabel("Moshing Recipe")
        heading.setObjectName("title")
        self.overflow = QToolButton()
        self.overflow.setObjectName("overflow")
        set_icon(self.overflow, "ellipsis")
        self.overflow.setToolTip("More recipe actions")
        self.overflow.setAccessibleName("More recipe actions")
        self.overflow.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        head = QHBoxLayout()
        head.addWidget(heading, 1)
        head.addWidget(self.overflow)
        rbox.addLayout(head)
        rbox.addWidget(scroll, 1)
        rbox.addWidget(self.output)
        rbox.addWidget(self.render_button)
        rbox.addWidget(self.output_name)

        left.setMinimumWidth(240)
        left.setMaximumWidth(420)  # the bin never balloons when the window grows
        centre.setMinimumWidth(360)
        splitter = ThinSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        for index, (panel, stretch) in enumerate(((left, 1), (centre, 4), (right, 2))):
            splitter.addWidget(panel)
            splitter.setStretchFactor(index, stretch)
        splitter.setSizes(splitter_sizes(self.width()))
        self.splitter = splitter
        self.setCentralWidget(splitter)

        # Jobs and Log share a small tabbed area under the media bin (one column for "what I
        # have" and "what is happening"), separated from the bin by a draggable thin splitter.
        self.jobs_panel = JobsPanel(self.jobs, lambda: self.prefs.reduce_motion)
        self.job_table = self.jobs_panel.table
        self.log_panel = LogPanel()
        self.bottom_tabs = QTabWidget()
        self.bottom_tabs.setObjectName("bottomTabs")
        self.bottom_tabs.setDocumentMode(True)
        self.bottom_tabs.addTab(self.jobs_panel, "Jobs")
        self.bottom_tabs.addTab(self.log_panel, "Log")
        self.bottom_tabs.setMinimumHeight(0)
        self.left_split = ThinSplitter(Qt.Orientation.Vertical)
        self.left_split.setChildrenCollapsible(False)
        self.left_split.addWidget(bin_part)
        self.left_split.addWidget(self.bottom_tabs)
        self.left_split.setStretchFactor(0, 3)
        self.left_split.setStretchFactor(1, 2)
        self.left_box.addWidget(self.left_split)

    @staticmethod
    def _icon_button(icon_name: str, tip: str) -> QToolButton:
        """A small flat icon button (the tooltip doubles as the accessible name)."""
        button = QToolButton()
        set_icon(button, icon_name)
        button.setToolTip(tip)
        button.setAccessibleName(tip.split("  (")[0])
        return button

    def _build_status(self) -> None:
        self.status_label = QLabel()
        self.status_label.setObjectName("statusLabel")
        self.status_label.setAccessibleName("Status")
        self.statusBar().addWidget(self.status_label, 1)
        # Plain "info" messages fade back to "Ready." after a few seconds; errors stay.
        self._status_timer = QTimer(self)
        self._status_timer.setSingleShot(True)
        self._status_timer.setInterval(self.STATUS_REVERT_MS)
        self._status_timer.timeout.connect(self._revert_status)
        self.tool_indicator = ToolIndicator()
        self.tool_indicator.clicked.connect(lambda: self.show_settings("ffglitch"))
        self.gpu_indicator = QLabel("GPU: checking...")
        self.gpu_indicator.setObjectName("caption")
        self.gpu_indicator.setAccessibleName("GPU backend in use")
        self.jobs_indicator = JobsIndicator()
        for widget in (self.tool_indicator, self.gpu_indicator, self.jobs_indicator):
            self.statusBar().addPermanentWidget(widget)

    def _action(
        self,
        menu: Any,
        text: str,
        slot: Callable[[], None],
        keys: str = "",
        checkable: bool = False,
        icon: str = "",
    ) -> QAction:
        action = QAction(text, self)
        action.setCheckable(checkable)
        action.setProperty("menu", str(getattr(menu, "title", lambda: "")()).replace("&", ""))
        if icon:
            set_icon(action, icon)
        if keys:
            action.setShortcut(QKeySequence(keys))
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            label = text.replace("&", "").rstrip(".")
            action.setToolTip(f"{label}  ({QKeySequence(keys).toString()})")  # toolbar tooltip
        action.triggered.connect(slot)
        menu.addAction(action)
        self.addAction(action)  # shortcuts keep working even if the menu bar is hidden
        return action

    def _build_actions(self) -> None:
        bar = self.menuBar()
        file_menu = bar.addMenu("&File")
        self.open_action = self._action(
            file_menu, "&Open video...", self.open_dialog, "Ctrl+O", icon="folder-open"
        )
        self.open_recipe_action = self._action(
            file_menu, "Open &recipe...", self.load_recipe_dialog, "Ctrl+Shift+O", icon="file-up"
        )
        self.save_action = self._action(
            file_menu, "&Save recipe...", self.save_recipe_dialog, "Ctrl+S", icon="save"
        )
        file_menu.addSeparator()
        self.recent_clips_menu = file_menu.addMenu("Open recent &video")
        self.recent_recipes_menu = file_menu.addMenu("Open recent r&ecipe")
        self.recent_clips_menu.aboutToShow.connect(self._fill_recent_clips)
        self.recent_recipes_menu.aboutToShow.connect(self._fill_recent_recipes)
        file_menu.addSeparator()
        self._action(file_menu, "&Quit", self._quit, "Ctrl+Q")

        edit_menu = bar.addMenu("&Edit")
        self.undo_action = self.undo_stack.createUndoAction(self, "&Undo")
        self.undo_action.setShortcut(QKeySequence("Ctrl+Z"))
        self.redo_action = self.undo_stack.createRedoAction(self, "&Redo")
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")])
        for action in (self.undo_action, self.redo_action):
            action.setProperty("menu", "Edit")
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            edit_menu.addAction(action)
            self.addAction(action)

        play = bar.addMenu("&Playback")
        self._action(play, "Play / pause", self.player.video.toggle_pause, "Space")
        self._action(play, "Step back one frame", lambda: self.player.video.step(-1), "Left")
        self._action(play, "Step forward one frame", lambda: self.player.video.step(1), "Right")
        self._action(play, "Toggle A / B", self.player.toggle_ab, "B")
        self._action(play, "Show / hide &partner clip", self.player.toggle_partner, "P")

        recipe = bar.addMenu("&Recipe")
        self.render_action = self._action(recipe, "&Export", self.render_full, "R")
        self.dice_action = self._action(
            recipe, "Roll the &dice", lambda: self.run_randomizer("dice"), "D", icon="dice-5"
        )
        self.mutate_action = self._action(
            recipe, "&Mutate...", self.open_mutate, "M", icon="shuffle"
        )
        self.copy_action = self._action(
            recipe, "&Copy as CLI command", self.copy_cli, "Ctrl+Shift+C", icon="copy"
        )
        overflow = QMenu(self.overflow)
        overflow.addAction(self.copy_action)
        overflow.addAction(self.open_recipe_action)
        overflow.addAction(self.save_action)
        self.overflow.setMenu(overflow)

        view = bar.addMenu("&View")
        group = QActionGroup(self)
        for name in PALETTES if len(PALETTES) > 1 else ():  # one theme: nothing to choose
            action = self._action(
                view, f"{name.capitalize()} theme", self._theme_setter(name), "", True
            )
            action.setChecked(self.prefs.theme == name)
            group.addAction(action)
        self.jobs_tab_action = self._action(
            view, "Jobs", lambda: self.show_bottom_tab(self.jobs_panel)
        )
        self.log_tab_action = self._action(
            view, "Log", lambda: self.show_bottom_tab(self.log_panel)
        )
        view.addSeparator()
        self.motion_action = self._action(view, "Reduce motion", self._toggle_motion, "", True)
        self.motion_action.setChecked(self.prefs.reduce_motion)
        self.settings_action = self._action(
            view, "&Settings...", self.show_settings, "Ctrl+,", icon="settings"
        )
        self._build_toolbar(view)

        help_menu = bar.addMenu("&Help")
        self._action(help_menu, "&Examples and tutorial", self.show_examples)
        self._action(help_menu, "&Documentation", self.open_docs, "F1")
        self._action(help_menu, "&Keyboard shortcuts", self.show_shortcuts, "Ctrl+/")
        self._action(help_menu, "Run &diagnostics...", self.run_diagnostics)
        help_menu.addSeparator()
        self._action(help_menu, "&About Moshpit Menagerie", self.show_about)

    # ----------------------------------------------------------------- recents, help

    def _fill_recent(self, menu: Any, kind: str, opener: Callable[[Path], None]) -> None:
        menu.clear()
        paths = self.ui_state.recent(kind)  # missing files are pruned here
        for path in paths:
            action = menu.addAction(path.name)
            action.setToolTip(str(path))
            action.setStatusTip(str(path))
            action.triggered.connect(lambda _c=False, p=path: opener(p))
        if not paths:
            menu.addAction("(none)").setEnabled(False)
        else:
            menu.addSeparator()
            menu.addAction("Clear list", lambda: self.ui_state.clear_recent(kind))

    def _fill_recent_clips(self) -> None:
        self._fill_recent(self.recent_clips_menu, "clips", self.open_file)

    def _fill_recent_recipes(self) -> None:
        self._fill_recent(self.recent_recipes_menu, "recipes", self.load_recipe)

    def _show_window(self, key: str, make: Callable[[], Any]) -> Any:
        """Open a non-modal help window (one instance per kind; reopening raises it)."""
        window = self._help_windows.get(key)
        if window is None or key == "shortcuts":  # the shortcut list is rebuilt, never stale
            window = make()
            self._help_windows[key] = window
        window.show()
        window.raise_()
        window.activateWindow()
        return window

    def show_shortcuts(self) -> None:
        self._show_window("shortcuts", lambda: ShortcutsWindow(self.actions()))

    def show_examples(self) -> None:
        """Open the welcome window and (once per session) render its example videos."""
        self._show_window("examples", lambda: WelcomeWindow(self.ui_state, self.gallery_seeder))
        self.gallery_seeder.start()

    def show_about(self) -> None:
        self._show_window("about", AboutWindow)

    def open_docs(self) -> None:
        """Open the documentation in the browser."""
        QDesktopServices.openUrl(QUrl(DOCS_URL))

    def run_diagnostics(self) -> None:
        """Run the ``doctor`` checks in a job and show the report in a selectable window."""
        window = self._show_window("diagnostics", DiagnosticsWindow)
        window.text.setPlainText("Running diagnostics...")

        def done(job: Job) -> None:
            if job.state is JobState.DONE:
                window.set_report(job.result)
            elif job.state is JobState.FAILED:
                window.set_report(f"The diagnostics failed:\n{job.error}")

        self.jobs.submit(
            "Diagnostics", lambda ctx: diagnostics_report(), kind="diagnostics", on_done=done
        )

    def _build_toolbar(self, view_menu: Any) -> None:
        """Main toolbar (icon + text); View > Toolbar shows or hides it.

        Render stays the primary button in the recipe panel.
        """
        bar = QToolBar("Main toolbar")
        bar.setObjectName("mainToolbar")
        bar.setMovable(False)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        for action in (self.open_action, self.open_recipe_action, self.save_action):
            bar.addAction(action)
        bar.addSeparator()
        bar.addAction(self.dice_action)
        bar.addAction(self.mutate_action)
        bar.addSeparator()
        bar.addAction(self.settings_action)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, bar)
        self.toolbar = bar
        view_menu.addAction(bar.toggleViewAction())

    def _connect(self) -> None:
        self.media.fileActivated.connect(self.load_source)
        self.media.message.connect(lambda m: self.set_status(m, "error"))
        self.media.filesAdded.connect(lambda _f: self._refresh_partners())
        self.media.filesRemoved.connect(self._files_removed)
        self.media.partnerRequested.connect(self.use_as_partner)
        self.player.empty.openRequested.connect(self.open_dialog)
        self.player.empty.filesDropped.connect(self._open_many)
        self.picker.modeChosen.connect(self.add_step)
        self.picker.randomChosen.connect(self.run_randomizer)
        self.step_list.currentRowChanged.connect(self.select_step)
        self.partner_box.currentIndexChanged.connect(self._partner_chosen)
        self.partner_picker.filesDropped.connect(self.partner_dropped)
        self.form.changed.connect(self.on_params_changed)
        self.form.regionsEdited.connect(lambda regions: self.timeline.set_regions(regions))
        self.timeline.regionsChanged.connect(self.on_timeline_regions)
        self.timeline.seekRequested.connect(self.player.seek)
        self.player.positionChanged.connect(self.timeline.set_position)
        self.player.showing.connect(self._show_types)
        self.player.error.connect(lambda m: self.set_status(m, "error"))
        self.seed_box.valueChanged.connect(self._seed_edited)
        self.step_list.reordered.connect(self.reorder_steps)
        self.step_list.removeRequested.connect(self.remove_step)
        self.step_list.duplicateRequested.connect(self.duplicate_step)
        self.step_list.moveRequested.connect(self.move_step)
        self.step_list.resetRequested.connect(self.form.reset)
        self.codec_box.currentIndexChanged.connect(self._codec_chosen)
        self.quality_box.valueChanged.connect(self._quality_chosen)
        self.jobs.jobChanged.connect(self._job_changed)
        self.jobs.jobAdded.connect(self._update_jobs_indicator)
        self.jobs.jobChanged.connect(self._update_jobs_indicator)
        self.prefs.reduceMotionChanged.connect(self.motion_action.setChecked)
        self.prefs.themeChanged.connect(lambda _name: refresh_icons(self))

    # ====================================================================== helpers

    # ================================================================ undo, title, layout

    def _snapshot(self) -> RecipeState:
        """The recipe state as the undo stack sees it."""
        return RecipeState.capture(
            self.steps,
            self.seed,
            self.codec,
            self.quality,
            str(self.source) if self.source else None,
            self.step_list.currentRow(),
        )

    def _record(self, text: str | None = None) -> None:
        """Push an undo step if the recipe differs from the last recorded state.

        With no ``text`` the step is named after the one thing that changed ("Edit repeats");
        edits of the same single parameter in quick succession merge into one step.
        """
        if self._restoring:
            return
        after, before = self._snapshot(), self._committed
        self._committed = after
        self._update_title()
        if after.same_content(before):
            return
        keys = changed_keys(before, after)
        merge_key = next(iter(keys)) if len(keys) == 1 and "structure" not in keys else None
        if text is None:
            if merge_key is None:
                text = "Edit parameters"
            elif ":" in merge_key:
                text = f"Edit {merge_key.split(':', 1)[1].replace('_', ' ')}"
            else:
                text = f"Change {merge_key}"
        self.undo_stack.push(StateCommand(text, before, after, self._apply_state, merge_key))

    def _apply_state(self, state: RecipeState) -> None:
        """Put a recorded state back (undo / redo); the preview follows through the debounce."""
        self._restoring = True
        try:
            self.steps = state.restored_steps()
            self.seed, self.codec, self.quality = state.seed, state.codec, state.quality
            for box, value in ((self.seed_box, self.seed), (self.quality_box, self.quality)):
                box.blockSignals(True)
                box.setValue(value)
                box.blockSignals(False)
            self.codec_box.blockSignals(True)
            self.output.set_codec(self.codec)
            self.codec_box.blockSignals(False)
            wanted = Path(state.source) if state.source else None
            if wanted != self.source:
                if wanted is None:
                    self.unload_source(keep_history=True)
                elif wanted.is_file():
                    self.media.add_file(wanted)
                    self.load_source(wanted, keep_history=True)
                else:
                    self.set_status(f"The clip {wanted.name} is no longer there.", "error")
            row = state.selected if 0 <= state.selected < len(self.steps) else None
            self._refresh_steps(row if row is not None else (0 if self.steps else None))
            self.schedule_preview()
        finally:
            self._restoring = False
        self._committed = self._snapshot()
        self._update_title()

    def _clean_changed(self, clean: bool) -> None:
        self.setWindowModified(not clean)  # the [*] in the title shows unsaved edits

    def _update_title(self) -> None:
        """``<clip> — <recipe file or 'unsaved recipe'>[*] — Moshpit Menagerie``."""
        if not (self.source or self.steps or self.recipe_path):
            self.setWindowTitle("Moshpit Menagerie")
            return
        clip = self.source.name if self.source else "no clip"
        recipe = self.recipe_path.name if self.recipe_path else "unsaved recipe"
        self.setWindowTitle(f"{clip} — {recipe}[*] — Moshpit Menagerie")

    def restore_ui_state(self) -> None:
        """Bring back the window geometry, dock layout and splitter sizes of the last session."""
        geometry = self.ui_state.get_bytes("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        docks = self.ui_state.get_bytes("window_state")
        if docks is not None:
            self.restoreState(docks)
        sizes = self.ui_state.get_ints("splitter")
        if len(sizes) == self.splitter.count() and all(size > 0 for size in sizes):
            self.splitter.setSizes(sizes)
        left = self.ui_state.get_ints("left_splitter")
        if len(left) == self.left_split.count() and all(size > 0 for size in left):
            self.left_split.setSizes(left)

    def save_ui_state(self) -> None:
        """Remember the layout (called when the window closes)."""
        self.ui_state.set_bytes("geometry", self.saveGeometry())
        self.ui_state.set_bytes("window_state", self.saveState())
        self.ui_state.set_ints("splitter", self.splitter.sizes())
        self.ui_state.set_ints("left_splitter", self.left_split.sizes())
        self.ui_state.save()

    def set_status(self, text: str, kind: str = "info") -> None:
        """The persistent status line (``info``, ``ok``, ``busy`` or ``error``)."""
        self.status_label.setText(text)
        self.status_label.setProperty("kind", kind)
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)
        self._status_timer.stop()
        if kind == "info":
            self._status_timer.start()

    def _revert_status(self) -> None:
        """A plain message has been up long enough: back to the neutral line."""
        self.status_label.setText("Ready.")
        self.status_label.setProperty("kind", "info")
        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

    def refresh_indicators(self) -> None:
        """Update the ffglitch and GPU indicators (start-up and after Settings are saved)."""
        found = {name: tools.find_tool(name) is not None for name in ("ffgac", "ffedit", "fflive")}
        detail = "\n".join(f"{n}: {'found' if ok else 'not found'}" for n, ok in found.items())
        self.tool_indicator.set_found(found["ffgac"] and found["ffedit"], detail)

        def work(ctx: JobContext) -> str:
            return gpu_label(hw.detect(cfg.load_config()))

        def done(job: Job) -> None:
            if job.state is JobState.DONE:
                self.gpu_indicator.setText(f"GPU: {job.result}")
            else:
                self.gpu_indicator.setText("GPU: unknown")

        self.jobs.submit("Detect GPU", work, kind="inspect", on_done=done)

    def _update_jobs_indicator(self, _job: object = None) -> None:
        active = self.jobs.active()
        known = [j.percent for j in active if j.percent is not None]
        percent = round(sum(known) / len(known)) if known else None
        self.jobs_indicator.set_state(len(active), percent, reduce_motion=self.prefs.reduce_motion)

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

    def show_settings(self, page: str | None = None) -> None:
        """Open Settings (optionally on one page, e.g. ``"ffglitch"``)."""
        self.settings.show()
        if page in PAGES:
            self.settings.show_page(page)
        self.settings.raise_()
        self.settings.activateWindow()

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
        """The Partner clip box changed: every step that still lacks its partner gets it."""
        filled = any(
            [self._fill_partner(step.mode, step.params) for step in self.steps]
        )  # all steps
        if filled:
            self.select_step(self.step_list.currentRow())  # redraws the form with the new path
            self.step_list.update_rows(self._step_rows())
            self._record("Set partner clip")
        self.refresh_partner_need()
        if filled:
            self.schedule_preview()
        else:
            self.update_partner_view()

    def steps_missing_partner(self) -> list[str]:
        """Display names of the steps whose partner-clip parameter is still empty."""
        waiting = []
        for step in self.steps:
            if any(not step.params.get(name) for name in self._file_params(step.mode)):
                waiting.append(display_name(step.mode))
        return waiting

    def refresh_partner_need(self) -> None:
        """Accent the Partner clip box while some step is waiting for its second clip."""
        self.partner_picker.set_needed(self.steps_missing_partner())

    def partner_dropped(self, paths: list[Path]) -> None:
        """Videos dropped on the Partner clip box: add them to the bin, use the first one."""
        for path in paths:
            self.media.add_file(path)
        if paths:
            self.use_as_partner(paths[0].expanduser().resolve())

    def show_bottom_tab(self, panel: QWidget) -> None:
        """View > Jobs / Log: raise that tab under the media bin."""
        self.bottom_tabs.setCurrentWidget(panel)

    def _open_many(self, paths: list[Path]) -> None:
        for path in paths:
            self.open_file(path)

    def use_as_partner(self, path: Path) -> None:
        """Make ``path`` the Partner clip (media bin context menu)."""
        index = self.partner_box.findData(str(path))
        if index >= 0:
            self.partner_box.setCurrentIndex(index)  # fires _partner_chosen

    def _files_removed(self, paths: list[Path]) -> None:
        """Clips left the bin: drop them from the Partner box and follow a lost selection."""
        if self.source is not None and self.source.resolve() in paths:
            self.unload_source()
        had = self.partner_box.currentData()
        self._refresh_partners()
        if had and self.partner_box.currentData() != had:
            self._partner_chosen()  # the chosen partner is gone: back to (none)
        self._refresh_markers()

    def unload_source(self, keep_history: bool = False) -> None:
        """The loaded clip left the bin: empty the player, timeline and previews.

        The recipe's steps stay (open another clip and carry on); in-flight preparation and
        preview jobs are cancelled and their late results ignored.
        """
        name = self.source.name if self.source else "the clip"
        self._gen += 1  # results of previews that are still running are ignored
        for kind in ("prepare", "preview", "partner"):
            self.jobs.cancel_kind(kind)
        self._debounce.stop()
        self.source = None
        self.plain_video = None
        self.preview_result = None
        self.duration, self.frame_count = 0.0, None
        self._types = {"A": None, "B": None}
        self._partner_src = None
        self._partner_types = None
        self.output_override = None
        self.player.clear()
        self.timeline.set_frames(self.timeline.types[:0], 0.0)
        if not keep_history:
            self.undo_stack.clear()
            self._committed = self._snapshot()
        self._update_title()
        self._refresh_output()
        self._refresh_markers()
        self.set_status(f"{name} was removed from the bin. Open a clip to carry on.", "info")

    def _refresh_markers(self) -> None:
        """Mark the loaded clip and the partner clip in the media bin."""
        self.media.set_markers(self.source, self.effective_partner())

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
        partner = self.effective_partner() if self.source is not None else None
        self._refresh_markers()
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
        self.player.set_partner(job.result["mp4"], partner.name)
        self.set_status(f"Partner clip {partner.name} is ready: use the Partner view (P).", "ok")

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
        """Where the full render goes: the chosen file, else a generated name.

        The generated name is ``<clip folder>/moshpit-out/<clip>-<modes>-s<seed>.mp4``
        (numbered if it exists).
        """
        if self.output_override is not None:
            return self.output_override
        assert self.source is not None
        modes = "+".join(dict.fromkeys(s.mode for s in self.steps))[:40] or "plain"
        suffix = ".mkv" if self.codec == "ffv1" else ".mp4"
        base = self.source.parent / "moshpit-out" / f"{self.source.stem}-{modes}-s{self.seed}"
        path, n = base.with_suffix(suffix), 2
        while path.exists():
            path, n = base.with_name(f"{base.name}-{n}").with_suffix(suffix), n + 1
        return path

    def _quality_chosen(self, quality: int) -> None:
        self.quality = quality
        self._record()

    def _codec_chosen(self) -> None:
        self.codec = self.output.codec()
        self._refresh_output()
        self._record()

    def choose_output(self) -> None:
        """Pick the output file for the full render ("Change..." in the Output section)."""
        if self.source is None:
            self.set_status("Open a clip first; then you can choose where to render.", "error")
            return
        start = str(self.output_override or self.default_output())
        name, _ = QFileDialog.getSaveFileName(self, "Render to", start)
        if name:
            self.output_override = Path(name)
            self._refresh_output()

    def _refresh_output(self) -> None:
        """Show the output file in the Output section and under the Render button."""
        if self.source is None:
            self.output.output_edit.setText("")
            self.output_name.setText("")
            return
        path = self.default_output()
        self.output.output_edit.setText(str(path))
        self.output.output_edit.setToolTip(str(path))
        self.output.output_edit.setCursorPosition(0)
        self.output_name.setText(f"→ {path.name}")
        self.output_name.setToolTip(str(path))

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
        self.ui_state.add_recent("clips", path)

    def load_source(self, path: Path, keep_history: bool = False) -> None:
        """Make ``path`` the current clip: prepare its proxy (job), then show it.

        Opening a clip starts a new undo history unless ``keep_history`` (an undo, or a loaded
        recipe whose own step must be undoable).
        """
        path = Path(path)
        self.source = path
        if not keep_history:
            self.undo_stack.clear()
            self._committed = self._snapshot()
        self._update_title()
        self.output_override = None  # a new clip gets its own default output name
        self._refresh_output()
        self.player.empty.set_preparing(path.name)  # shown only while no clip has been loaded
        self._refresh_markers()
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
        if path == self.source:
            self.player.empty.set_preparing(None)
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
        self._record(f"Add {display_name(mode_name)}")
        self.schedule_preview()

    def remove_step(self) -> None:
        row = self.step_list.currentRow()
        if row < 0:
            return
        removed = display_name(self.steps[row].mode)
        del self.steps[row]
        self._refresh_steps(min(row, len(self.steps) - 1))
        self._record(f"Remove {removed}")
        self.schedule_preview()

    def duplicate_step(self) -> None:
        """Insert a copy of the selected step right after it and select the copy."""
        row = self.step_list.currentRow()
        if row < 0:
            return
        original = self.steps[row]
        self.steps.insert(row + 1, Step(original.mode, copy.deepcopy(original.params)))
        self._refresh_steps(row + 1)
        self._record(f"Duplicate {display_name(original.mode)}")
        self.schedule_preview()

    def move_step(self, delta: int) -> None:
        row = self.step_list.currentRow()
        target = row + delta
        if row < 0 or not 0 <= target < len(self.steps):
            return
        self.steps[row], self.steps[target] = self.steps[target], self.steps[row]
        self._refresh_steps(target)
        self._record("Move step")
        self.schedule_preview()

    def reorder_steps(self, order: list[int]) -> None:
        """Apply a drag-and-drop permutation (``order[i]`` = old index of the new row ``i``)."""
        if sorted(order) != list(range(len(self.steps))):
            self._refresh_steps(self.step_list.currentRow())  # stale event: resync the list
            return
        selected = self.step_list.currentRow()
        self.steps = [self.steps[i] for i in order]
        self._refresh_steps(selected)
        self._record("Reorder steps")
        self.schedule_preview()

    def _step_rows(self) -> list[StepRow]:
        return [
            StepRow(
                display_name(step.mode),
                step_summary(get_mode(step.mode), step.params),
                region_count(step.params),
            )
            for step in self.steps
        ]

    def _refresh_steps(self, select: int | None = None) -> None:
        self.step_list.blockSignals(True)
        self.step_list.set_rows(self._step_rows())
        self.step_list.blockSignals(False)
        if select is not None and 0 <= select < len(self.steps):
            self.step_list.setCurrentRow(select)
            self.select_step(select)
        else:
            self.select_step(-1)
        self._refresh_step_controls()
        self._refresh_output()
        self.refresh_partner_need()

    def _refresh_step_controls(self) -> None:
        """Enable the step buttons that make sense for the selection; show the empty hint."""
        row, count = self.step_list.currentRow(), len(self.steps)
        self.step_hint.setVisible(count == 0)
        self.step_list.setVisible(count > 0)
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < count - 1)
        self.duplicate_button.setEnabled(row >= 0)
        self.remove_button.setEnabled(row >= 0)
        self.steps_label.setText(f"EFFECTS ({count})" if count else "EFFECTS")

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
        self._refresh_step_controls()

    def on_params_changed(self) -> None:
        row = self.step_list.currentRow()
        if 0 <= row < len(self.steps):
            self.steps[row].params = self.form.values()
            self.step_list.update_rows(self._step_rows())
            self._refresh_output()
            self.refresh_partner_need()
            self._record()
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
        self._refresh_output()
        self._record()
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
        waiting = self.steps_missing_partner()
        if waiting:  # never render a step that has no second clip: it would only fail
            self._gen += 1  # a preview that is still running is out of date
            self.set_status(
                f"Preview paused: {', '.join(dict.fromkeys(waiting))} needs a partner clip "
                "(top of the recipe).",
                "error",
            )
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
            self.apply_recipe(job.result, undo_text=job.title)
            self.set_status(f"Rolled a recipe with {len(self.steps)} step(s) (seed {seed}).", "ok")

    # =================================================================== recipes/IO

    def apply_recipe(self, recipe: Recipe, undo_text: str = "Open recipe") -> None:
        """Make ``recipe`` the current document (and load its clip if it is a different one).

        This is one undo step called ``undo_text`` (dice roll, adopted mutant, opened recipe).
        """
        self.steps = [Step(s.mode, dict(s.params)) for s in recipe.steps]
        self.seed, self.codec, self.quality = recipe.seed, recipe.codec, recipe.quality
        self.output_override = None  # a loaded recipe renders to its own default name
        for box, value in ((self.seed_box, self.seed), (self.quality_box, self.quality)):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self.codec_box.blockSignals(True)
        self.output.set_codec(self.codec)
        self.codec_box.blockSignals(False)
        self._refresh_steps(0 if self.steps else None)
        source = Path(recipe.main_input().path) if recipe.inputs else None
        if source is not None and source != self.source and source.is_file():
            self.media.add_file(source)
            self.load_source(source, keep_history=True)  # the preview follows once it is ready
        else:
            self.schedule_preview()
        self._record(undo_text)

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

        saved_at = self.undo_stack.index()

        def done(job: Job) -> None:
            if job.state is JobState.DONE:
                self.recipe_path = path
                if self.undo_stack.index() == saved_at:  # not edited while it was being saved
                    self.undo_stack.setClean()
                self.ui_state.add_recent("recipes", path)
                self._update_title()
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
        self.recipe_path = path
        self.undo_stack.setClean()  # what was just opened is what is on disk
        self.ui_state.add_recent("recipes", path)
        self._update_title()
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
            self.set_status("Nothing to export yet: open a clip and add a mosh effect.", "error")
            return
        waiting = self.steps_missing_partner()
        if waiting:
            self.set_status(
                f"Cannot export: {', '.join(dict.fromkeys(waiting))} needs a partner clip "
                "(top of the recipe).",
                "error",
            )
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
            self.mutate_view.adopted.connect(
                lambda r: self.apply_recipe(r, undo_text="Adopt mutant")
            )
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

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 (Qt API)
        """Watch for the window moving to a screen with another scale factor."""
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None and not self._watching_screen:
            self._watching_screen = True
            handle.screenChanged.connect(lambda _s: QTimer.singleShot(0, self.refresh_size_hints))

    def refresh_size_hints(self) -> None:
        """Re-derive the window's minimum size after a move between screens.

        The window manager is told the minimum size in device pixels when the window is
        mapped. After a move from a 1.5x screen to a 1x screen that old, larger hint stayed in
        force and the window could not be made smaller; clearing the constraint and letting
        the layout set it again re-sends it for the new screen.
        """
        self.setMinimumSize(0, 0)
        layout = self.layout()
        if layout is not None:
            layout.invalidate()
            layout.activate()
        handle = self.windowHandle()
        if handle is not None:
            handle.setMinimumSize(self.minimumSizeHint())
        log.info("window minimum size is now %s", self.minimumSizeHint())

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 (Qt API)
        busy = [j for j in self.jobs.active() if j.kind not in BACKGROUND_KINDS]
        answer = ask_exit(self, self.exit_prompts, len(busy), self.work_done())
        if answer is None:
            event.ignore()  # the user wants to keep working: stay open
            return
        self.save_ui_state()
        self.key_guard.uninstall()
        self.jobs.shutdown()
        self.log_panel.detach()
        self.player.shutdown()
        if self.mutate_view is not None:
            self.mutate_view.close()
        self.settings.close()
        for help_window in self._help_windows.values():
            help_window.close()  # a lingering top-level window would keep the app running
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
    if should_show_on_start(window.ui_state):
        window.show_examples()
    for name in args[1:]:
        if Path(name).is_file():
            window.open_file(Path(name))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
