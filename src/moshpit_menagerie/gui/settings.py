"""Settings: a non-modal dialog with a sidebar of pages (Appearance, ffglitch, GPU, Cache).

It writes the same ``config.toml`` as ``moshpit-menagerie config set``.  The ffglitch checks
update as you type, using exactly the lookup the rest of the program uses (so what you see is
what will be found).  Appearance changes preview live; closing the dialog without **Save**
puts the theme and reduce-motion setting back, and reopening it shows what is saved.
**Restore defaults** fills the fields with the defaults (nothing is written until Save).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.core import config as cfg
from moshpit_menagerie.core import hw, tools
from moshpit_menagerie.core.cache import (
    cache_size,
    clear_cache,
    human_size,
)
from moshpit_menagerie.gui.elided_label import ElidedLabel
from moshpit_menagerie.gui.help_windows import FFGLITCH_URL
from moshpit_menagerie.gui.theme import PALETTES, SPACE_M, Prefs, active_palette

POLICY_LABELS = {
    "ask": "Ask me on exit",
    "clear": "Always clear on exit",
    "prune": "Auto-trim (keep under a size)",
    "keep": "Never clear",
}
PAGES = ("Appearance", "ffglitch", "GPU", "Cache")


def _form() -> QFormLayout:
    form = QFormLayout()
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    return form


def _page(title: str, intro: str, form: QFormLayout, *extra: QWidget) -> QWidget:
    """A settings page: a heading, one line of explanation, the form and any extra widgets."""
    page = QWidget()
    page.setObjectName("plain")
    layout = QVBoxLayout(page)
    layout.setSpacing(SPACE_M)
    heading = QLabel(title)
    heading.setObjectName("title")
    hint = QLabel(intro)
    hint.setObjectName("hint")
    hint.setWordWrap(True)
    layout.addWidget(heading)
    layout.addWidget(hint)
    layout.addLayout(form)
    for widget in extra:
        layout.addWidget(widget)
    layout.addStretch(1)
    return page


class SettingsWindow(QDialog):
    """See the module docstring."""

    saved = Signal()
    status = Signal(str)

    def __init__(self, prefs: Prefs) -> None:
        super().__init__()
        self.prefs = prefs
        self.setModal(False)  # work goes on while it is open
        self.setWindowTitle("Moshpit Menagerie - settings")
        self.resize(780, 560)
        self._baseline = (prefs.theme, prefs.reduce_motion)  # what a plain Close goes back to

        # --- Appearance
        self.theme = QComboBox()
        self.theme.addItems(list(PALETTES))
        self.reduce = QCheckBox("Reduce motion (no busy animations, previews don't autoplay)")
        look_form = _form()
        look_form.addRow("Theme", self.theme)
        look_form.addRow("", self.reduce)
        look_form.setRowVisible(0, len(PALETTES) > 1)  # one theme: nothing to choose
        look_page = _page("Appearance", "Changes show at once; Save keeps them.", look_form)

        # --- ffglitch
        self.ffglitch = QLineEdit()
        self.ffglitch.setPlaceholderText("folder containing ffgac, ffedit and fflive")
        browse = QPushButton("Browse...")
        row = QHBoxLayout()
        row.addWidget(self.ffglitch, 1)
        row.addWidget(browse)
        self.tool_marks = {name: ElidedLabel() for name in tools.FFGLITCH_TOOLS}
        ff_form = _form()
        ff_form.addRow("ffglitch folder", row)
        for name, label in self.tool_marks.items():
            ff_form.addRow(name, label)
        self.tool_hint = QLabel(
            f'ffglitch is a separate project: download it from <a href="{FFGLITCH_URL}">'
            "ffglitch.org</a>, "
            "unpack it anywhere, then choose its folder above. From a terminal: "
            "<code>moshpit-menagerie config set ffglitch_dir /path/to/ffglitch</code>"
        )
        self.tool_hint.setWordWrap(True)
        link_colours = self.tool_hint.palette()
        link_colours.setColor(QPalette.ColorRole.Link, QColor(active_palette().accent_alt))
        self.tool_hint.setPalette(link_colours)  # the default blue is unreadable on dark
        self.tool_hint.setOpenExternalLinks(True)
        self.tool_hint.setTextFormat(Qt.TextFormat.RichText)
        self.tool_hint.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextBrowserInteraction
            | Qt.TextInteractionFlag.TextSelectableByMouse
        )
        ff_page = _page(
            "ffglitch",
            "The motion-vector and transfer modes need ffglitch's tools.",
            ff_form,
            self.tool_hint,
        )

        # --- GPU
        self.backend = QComboBox()
        self.backend.addItems(cfg.GPU_BACKENDS)
        self.device = QComboBox()
        self.device.addItem("(automatic)", "")
        self.devices = hw.list_devices()
        for d in self.devices:
            self.device.addItem(f"{d.ident}: {d.description}", d.ident)
        self.backend.setToolTip("auto = NVIDIA CUDA, then VAAPI/QSV, then CPU.")
        self.device.setToolTip(
            "Pin a GPU on hybrid laptops (NVIDIA index or /dev/dri render node)."
        )
        gpu_form = _form()
        gpu_form.addRow("GPU backend", self.backend)
        gpu_form.addRow("GPU device", self.device)
        self.device_list = QLabel(self._device_text())
        self.device_list.setObjectName("hint")
        self.device_list.setWordWrap(True)
        self.device_list.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        gpu_page = _page(
            "GPU", "Used for decoding, scaling and encoding.", gpu_form, self.device_list
        )

        # --- Cache
        self.cache_dir = QLineEdit()
        self.cache_info = ElidedLabel()
        self.clear_button = QPushButton("Clear cache")
        self.clear_button.setObjectName("danger")
        self._confirm_timer = QTimer(self)
        self._confirm_timer.setSingleShot(True)
        self._confirm_timer.timeout.connect(self._reset_clear_button)
        self.policy = QComboBox()
        for key, text in POLICY_LABELS.items():
            self.policy.addItem(text, key)
        self.policy.setToolTip("What to do with the cache when the program closes.")
        self.max_gb = QDoubleSpinBox()
        self.max_gb.setRange(0.1, 1000.0)
        self.max_gb.setDecimals(1)
        self.max_gb.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.max_gb.setSuffix(" GB")
        self.max_gb.setToolTip("Auto-trim keeps the cache under this size.")
        self.max_age = QSpinBox()
        self.max_age.setRange(0, 3650)
        self.max_age.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.max_age.setSpecialValueText("no limit")
        self.max_age.setSuffix(" days")
        self.max_age.setToolTip("Auto-trim also deletes entries unused for longer than this.")
        self.reprompt_button = QPushButton("Show the exit prompt again")
        self.reprompt_button.setToolTip("Switch the policy back to “Ask on exit”.")
        cache_form = _form()
        cache_form.addRow("Cache folder", self.cache_dir)
        cache_form.addRow("In use", self.cache_info)
        cache_form.addRow("When closing", self.policy)
        cache_form.addRow("Keep under", self.max_gb)
        cache_form.addRow("Delete after", self.max_age)
        cache_form.addRow("", self.reprompt_button)
        cache_form.addRow("", self.clear_button)
        cache_page = _page(
            "Cache",
            "Previews and prepared clips; renders and recipes are never touched.",
            cache_form,
        )

        # --- shell: sidebar | pages, buttons underneath
        self.pages = QStackedWidget()
        self.sidebar = QListWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(160)
        self.sidebar.setAccessibleName("Settings pages")
        for name, page in zip(PAGES, (look_page, ff_page, gpu_page, cache_page), strict=True):
            entry = QListWidgetItem(name)
            entry.setSizeHint(QSize(120, 42))  # tall enough to hit comfortably
            self.sidebar.addItem(entry)
            scroll = QScrollArea()  # a short window scrolls a page instead of clipping it
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
        self.sidebar.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.sidebar.setCurrentRow(0)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.RestoreDefaults
            | QDialogButtonBox.StandardButton.Close
        )
        self.save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setObjectName("primary")
        self.defaults_button = self.buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults)
        self.where = ElidedLabel(f"Written to {cfg.config_path()}")
        self.where.setObjectName("hint")
        body = QHBoxLayout()
        body.addWidget(self.sidebar)
        body.addWidget(self.pages, 1)
        foot = QHBoxLayout()
        foot.addWidget(self.where, 1)
        foot.addWidget(self.buttons)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addLayout(foot)

        browse.clicked.connect(self._browse)
        self.ffglitch.textChanged.connect(self.check_tools)
        self.cache_dir.textChanged.connect(self.refresh_cache)
        self.clear_button.clicked.connect(self._clear_clicked)
        self.policy.currentIndexChanged.connect(self._policy_changed)
        self.reprompt_button.clicked.connect(self._reprompt)
        self.buttons.accepted.connect(self.save)
        self.defaults_button.clicked.connect(self.restore_defaults)
        self.buttons.rejected.connect(self.reject)
        self.theme.currentTextChanged.connect(lambda t: prefs.set_theme(t, save=False))
        self.reduce.toggled.connect(lambda v: prefs.set_reduce_motion(v, save=False))
        prefs.themeChanged.connect(self._follow_theme)  # the menu can change these too
        prefs.reduceMotionChanged.connect(self._follow_reduce_motion)
        self.load_from_config()

    # ------------------------------------------------------------------- pages

    def show_page(self, name: str) -> None:
        """Select a page by name (``"ffglitch"``, ``"GPU"``...)."""
        if name in PAGES:
            self.sidebar.setCurrentRow(PAGES.index(name))

    def _device_text(self) -> str:
        if not self.devices:
            return "No GPU was found: the CPU is used for everything."
        lines = [f"{d.ident}: {d.description}" for d in self.devices]
        return "Detected devices\n" + "\n".join(lines)

    # ---------------------------------------------------------- load / defaults

    def load_from_config(self) -> None:
        """Fill every field from ``config.toml`` and the current preferences."""
        config = cfg.load_config()
        self._fill(config, self.prefs.theme, self.prefs.reduce_motion)

    def _fill(self, config: cfg.Config, theme_name: str, reduce_motion: bool) -> None:
        self.ffglitch.setText(config.ffglitch_dir)
        self.backend.setCurrentText(config.gpu_backend)
        self.device.setCurrentIndex(max(self.device.findData(config.gpu_device), 0))
        self.cache_dir.setText(config.cache_dir)
        self.cache_dir.setPlaceholderText(str(cfg.default_cache_dir()))
        self.policy.setCurrentIndex(max(self.policy.findData(config.cache_policy), 0))
        self.max_gb.setValue(float(config.cache_max_gb))
        self.max_age.setValue(int(float(config.cache_max_age_days)))
        self.theme.setCurrentText(theme_name)
        self.reduce.setChecked(reduce_motion)
        self.check_tools()
        self.refresh_cache()
        self._policy_changed()

    def restore_defaults(self) -> None:
        """Put the defaults in the fields (and preview the appearance); Save writes them."""
        defaults = cfg.Config()
        self._fill(defaults, defaults.theme, defaults.reduce_motion == "true")
        self.status.emit("Defaults restored in the form; press Save to keep them.")

    def _follow_theme(self, name: str) -> None:
        self.theme.blockSignals(True)
        self.theme.setCurrentText(name)
        self.theme.blockSignals(False)

    def _follow_reduce_motion(self, value: bool) -> None:
        self.reduce.blockSignals(True)
        self.reduce.setChecked(value)
        self.reduce.blockSignals(False)

    # ---------------------------------------------------------------------- checks

    def check_tools(self) -> None:
        """Mark each ffglitch tool ✓/✗ using the real lookup with the typed folder."""
        typed = self.ffglitch.text().strip() or None
        for name, label in self.tool_marks.items():
            tool = tools.find_tool(name, typed)
            label.setText(f"✓ {tool.path}" if tool else "✗ not found in that folder or on PATH")
            label.setObjectName("ok" if tool else "bad")
            label.style().unpolish(label)
            label.style().polish(label)
        self.tool_hint.setVisible(not self.all_tools_found())

    def all_tools_found(self) -> bool:
        return all(label.objectName() == "ok" for label in self.tool_marks.values())

    def refresh_cache(self) -> None:
        directory = Path(self.cache_dir.text().strip() or cfg.default_cache_dir()).expanduser()
        self.cache_info.setText(f"{human_size(cache_size(directory))} in {directory}")

    def _browse(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "ffglitch folder", self.ffglitch.text())
        if chosen:
            self.ffglitch.setText(chosen)

    # ------------------------------------------------------------------ cache clear

    def _clear_clicked(self) -> None:
        """Two-step button (no modal dialog): first click arms it, second click clears."""
        if self._confirm_timer.isActive():
            self._confirm_timer.stop()
            directory = Path(self.cache_dir.text().strip() or cfg.default_cache_dir())
            clear_cache(directory.expanduser())
            self._reset_clear_button()
            self.refresh_cache()
            self.status.emit("Cache cleared.")
        else:
            self.clear_button.setText("Click again to really clear")
            self._confirm_timer.start(4000)

    def _reset_clear_button(self) -> None:
        self.clear_button.setText("Clear cache")

    # ---------------------------------------------------------------- cleanup policy

    def load_policy(self) -> None:
        """Show the policy currently in ``config.toml`` (the exit prompt can change it)."""
        config = cfg.load_config()
        self.policy.setCurrentIndex(max(self.policy.findData(config.cache_policy), 0))
        self.max_gb.setValue(float(config.cache_max_gb))
        self.max_age.setValue(int(float(config.cache_max_age_days)))
        self._policy_changed()

    def _policy_changed(self) -> None:
        key = self.policy.currentData()
        for widget in (self.max_gb, self.max_age):
            widget.setEnabled(key == "prune")
        self.reprompt_button.setVisible(key != "ask")

    def _reprompt(self) -> None:
        """Bring the exit prompt back (saved at once: this is a one-click undo)."""
        try:
            cfg.set_value("cache_policy", "ask")
        except cfg.ConfigError as exc:
            self.status.emit(f"Not saved: {exc}")
            return
        self.policy.setCurrentIndex(self.policy.findData("ask"))
        self.status.emit("The exit prompt will be shown again.")

    # ------------------------------------------------------- opening and closing

    def showEvent(self, event: object) -> None:  # noqa: N802 (Qt API)
        """Opening shows what is saved (unsaved typing from an earlier visit is dropped)."""
        self._baseline = (self.prefs.theme, self.prefs.reduce_motion)
        self.load_from_config()
        super().showEvent(event)  # type: ignore[arg-type]

    def reject(self) -> None:
        """Close without saving: undo the live appearance preview."""
        theme_name, motion = self._baseline
        if self.prefs.theme != theme_name:
            self.prefs.set_theme(theme_name, save=False)
        if self.prefs.reduce_motion != motion:
            self.prefs.set_reduce_motion(motion, save=False)
        super().reject()

    # ------------------------------------------------------------------------ save

    def save(self) -> None:
        """Write everything to config.toml (errors are shown in the status line, not a dialog)."""
        try:
            cfg.set_value("ffglitch_dir", self.ffglitch.text().strip())
            cfg.set_value("gpu_backend", self.backend.currentText())
            cfg.set_value("gpu_device", str(self.device.currentData() or ""))
            cfg.set_value("cache_dir", self.cache_dir.text().strip())
            cfg.set_value("cache_policy", str(self.policy.currentData()))
            cfg.set_value("cache_max_gb", str(self.max_gb.value()))
            cfg.set_value("cache_max_age_days", str(self.max_age.value()))
            self.prefs.set_theme(self.theme.currentText())
            self.prefs.set_reduce_motion(self.reduce.isChecked())
        except cfg.ConfigError as exc:
            self.status.emit(f"Settings not saved: {exc}")
            return
        self._baseline = (self.prefs.theme, self.prefs.reduce_motion)
        hw.clear_cache()
        self.status.emit("Settings saved.")
        self.saved.emit()


__all__ = ["PAGES", "POLICY_LABELS", "SettingsWindow", "human_size"]
