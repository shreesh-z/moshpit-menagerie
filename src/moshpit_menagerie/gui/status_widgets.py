"""Permanent indicators at the right of the status bar: ffglitch, GPU, active jobs."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QToolButton, QWidget

from moshpit_menagerie.core.hw import HwProfile
from moshpit_menagerie.gui.icons import set_icon


def gpu_label(profile: HwProfile) -> str:
    """``CUDA · RTX 4070 Laptop GPU``, ``VAAPI · Intel ...`` or ``CPU``."""
    if profile.backend == "cpu":
        return "CPU"
    kind = "nvidia" if profile.backend == "cuda" else "render-node"
    devices = [d for d in profile.devices if d.kind == kind]
    pinned = [d for d in devices if d.ident == profile.pinned_device]
    chosen = pinned or devices
    name = chosen[0].description if chosen else ""
    for prefix in ("NVIDIA GeForce ", "NVIDIA "):
        name = name.removeprefix(prefix)
    return f"{profile.backend.upper()} · {name}" if name else profile.backend.upper()


class ToolIndicator(QToolButton):
    """``ffglitch ✓`` / ``ffglitch ✗`` (icon + word); a click opens Settings."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("indicator")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setAccessibleName("ffglitch status")
        self.set_found(False, "")

    def set_found(self, found: bool, detail: str) -> None:
        self.setText("ffglitch found" if found else "ffglitch missing")
        set_icon(self, "check" if found else "x")
        self.setToolTip(detail + "\nClick to open Settings.")


class JobsIndicator(QWidget):
    """``2 jobs running`` with a mini progress bar (busy while no percentage is known)."""

    clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("plain")
        self.label = QLabel("No jobs running")
        self.label.setObjectName("caption")
        self.bar = QProgressBar()
        self.bar.setObjectName("mini")
        self.bar.setFixedSize(90, 10)
        self.bar.setTextVisible(False)
        self.bar.setVisible(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)

    def set_state(self, count: int, percent: int | None, *, reduce_motion: bool) -> None:
        """Show ``count`` active jobs; ``percent`` is the mean of those that know theirs."""
        if count == 0:
            self.label.setText("No jobs running")
            self.bar.setVisible(False)
            return
        self.label.setText(f"{count} job{'s' if count != 1 else ''} running")
        self.bar.setVisible(True)
        if percent is None and not reduce_motion:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(percent or 0)
