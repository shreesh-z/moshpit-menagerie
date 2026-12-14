"""Settings window: ffglitch directory (with live checks), GPU, cache, appearance.

It is a normal window, not a modal dialog, and writes the same ``config.toml`` as
``moshpit-menagerie config set``.  The ffglitch checks update as you type, using exactly the
lookup the rest of the program uses (so what you see is what will be found).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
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
from moshpit_menagerie.gui.theme import Prefs

POLICY_LABELS = {
    "ask": "Ask me on exit",
    "clear": "Always clear on exit",
    "prune": "Auto-trim (keep under a size)",
    "keep": "Never clear",
}


class SettingsWindow(QWidget):
    """See the module docstring."""

    saved = Signal()
    status = Signal(str)

    def __init__(self, prefs: Prefs) -> None:
        super().__init__()
        self.prefs = prefs
        self.setWindowTitle("Moshpit Menagerie - settings")
        self.resize(680, 720)
        config = cfg.load_config()

        self.ffglitch = QLineEdit(config.ffglitch_dir)
        self.ffglitch.setPlaceholderText("folder containing ffgac, ffedit and fflive")
        browse = QPushButton("Browse...")
        row = QHBoxLayout()
        row.addWidget(self.ffglitch, 1)
        row.addWidget(browse)
        self.tool_marks = {name: QLabel() for name in tools.FFGLITCH_TOOLS}
        ff_form = QFormLayout()
        ff_form.addRow("ffglitch folder", row)
        for name, label in self.tool_marks.items():
            ff_form.addRow(name, label)
        ff_box = QGroupBox("ffglitch")
        ff_box.setLayout(ff_form)

        self.backend = QComboBox()
        self.backend.addItems(cfg.GPU_BACKENDS)
        self.backend.setCurrentText(config.gpu_backend)
        self.device = QComboBox()
        self.device.addItem("(automatic)", "")
        for d in hw.list_devices():
            self.device.addItem(f"{d.ident}: {d.description}", d.ident)
        index = self.device.findData(config.gpu_device)
        self.device.setCurrentIndex(max(index, 0))
        self.backend.setToolTip("auto = NVIDIA CUDA, then VAAPI/QSV, then CPU.")
        self.device.setToolTip(
            "Pin a GPU on hybrid laptops (NVIDIA index or /dev/dri render node)."
        )
        gpu_form = QFormLayout()
        gpu_form.addRow("GPU backend", self.backend)
        gpu_form.addRow("GPU device", self.device)
        gpu_box = QGroupBox("GPU")
        gpu_box.setLayout(gpu_form)

        self.cache_dir = QLineEdit(config.cache_dir)
        self.cache_dir.setPlaceholderText(str(cfg.default_cache_dir()))
        self.cache_info = QLabel()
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
        self.max_gb.setSuffix(" GB")
        self.max_gb.setToolTip("Auto-trim keeps the cache under this size.")
        self.max_age = QSpinBox()
        self.max_age.setRange(0, 3650)
        self.max_age.setSpecialValueText("no limit")
        self.max_age.setSuffix(" days")
        self.max_age.setToolTip("Auto-trim also deletes entries unused for longer than this.")
        self.reprompt_button = QPushButton("Show the exit prompt again")
        self.reprompt_button.setToolTip("Switch the policy back to \u201cAsk on exit\u201d.")
        cache_form = QFormLayout()
        cache_form.addRow("Cache folder", self.cache_dir)
        cache_form.addRow("In use", self.cache_info)
        cache_form.addRow("When closing", self.policy)
        cache_form.addRow("Keep under", self.max_gb)
        cache_form.addRow("Delete after", self.max_age)
        cache_form.addRow("", self.reprompt_button)
        cache_form.addRow("", self.clear_button)
        cache_box = QGroupBox("Cache")
        cache_box.setLayout(cache_form)

        self.theme = QComboBox()
        self.theme.addItems(["loud", "calm"])
        self.theme.setCurrentText(prefs.theme)
        self.reduce = QCheckBox("Reduce motion (no busy animations, previews don't autoplay)")
        self.reduce.setChecked(prefs.reduce_motion)
        look_form = QFormLayout()
        look_form.addRow("Theme", self.theme)
        look_form.addRow("", self.reduce)
        look_box = QGroupBox("Appearance")
        look_box.setLayout(look_form)

        self.save_button = QPushButton("Save settings")
        self.save_button.setObjectName("primary")
        self.where = QLabel(f"Written to {cfg.config_path()}")
        self.where.setObjectName("hint")
        # The page scrolls, so the window can be smaller than its content on small screens.
        page = QWidget()
        layout = QVBoxLayout(page)
        for box in (ff_box, gpu_box, cache_box, look_box):
            layout.addWidget(box)
        layout.addWidget(self.save_button)
        layout.addWidget(self.where)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(page)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        browse.clicked.connect(self._browse)
        self.ffglitch.textChanged.connect(self.check_tools)
        self.cache_dir.textChanged.connect(self.refresh_cache)
        self.clear_button.clicked.connect(self._clear_clicked)
        self.policy.currentIndexChanged.connect(self._policy_changed)
        self.reprompt_button.clicked.connect(self._reprompt)
        self.save_button.clicked.connect(self.save)
        self.theme.currentTextChanged.connect(lambda t: prefs.set_theme(t, save=False))
        self.reduce.toggled.connect(lambda v: prefs.set_reduce_motion(v, save=False))
        prefs.themeChanged.connect(self._follow_theme)  # the menu can change these too
        prefs.reduceMotionChanged.connect(self._follow_reduce_motion)
        self.check_tools()
        self.refresh_cache()
        self.load_policy()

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
            ok = tool is not None
            label.setText(f"✓ {tool.path}" if tool else "✗ not found in that folder or on PATH")
            label.setObjectName("ok" if ok else "bad")
            label.style().unpolish(label)
            label.style().polish(label)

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

    def showEvent(self, event: object) -> None:  # noqa: N802 (Qt API)
        self.load_policy()
        super().showEvent(event)  # type: ignore[arg-type]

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
        hw.clear_cache()
        self.status.emit("Settings saved.")
        self.saved.emit()
