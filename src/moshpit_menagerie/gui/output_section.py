"""The collapsible "Output" settings: partner clip, seed, codec, quality and output file.

Codec names are shown as friendly labels; the combo stores the real :data:`CODECS` keys as
item data, so recipes and the CLI are untouched.  Quality is a slider whose right end means
"better quality" although the stored value is a constant-quality number where *lower* is
better (the slider is inverted, the value is not).
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from moshpit_menagerie.gui.collapsible import CollapsibleSection
from moshpit_menagerie.gui.icons import set_icon
from moshpit_menagerie.gui.theme import SPACE_M, SPACE_S
from moshpit_menagerie.render.encode import CODECS

CODEC_LABELS = {
    "h264": "H.264 (MP4)",
    "hevc": "HEVC (MP4)",
    "av1": "AV1 (MP4)",
    "ffv1": "FFV1 lossless (MKV)",
}
QUALITY_MAX = 51


class QualityField(QWidget):
    """Slider (right = better quality) plus the constant-quality number it stands for."""

    valueChanged = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("plain")
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, QUALITY_MAX)
        self.slider.setMinimumHeight(32)
        self.value_label = QLabel()
        self.value_label.setMinimumWidth(56)
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        low, high = QLabel("smaller file"), QLabel("better quality")
        for caption in (low, high):
            caption.setObjectName("caption")
        high.setAlignment(Qt.AlignmentFlag.AlignRight)
        ends = QHBoxLayout()
        ends.addWidget(low)
        ends.addWidget(high)
        top = QHBoxLayout()
        top.addWidget(self.slider, 1)
        top.addWidget(self.value_label)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(top)
        layout.addLayout(ends)
        self.slider.setToolTip("Constant quality (CQ/CRF): the number shown is lower = better.")
        self.slider.valueChanged.connect(self._moved)
        self.setValue(20)

    @staticmethod
    def _to_slider(quality: int) -> int:
        return QUALITY_MAX - quality

    def value(self) -> int:
        """The stored constant-quality number (lower is better)."""
        return QUALITY_MAX - self.slider.value()

    def setValue(self, quality: int) -> None:  # noqa: N802 (Qt-style name: drop-in for a spin box)
        self.slider.setValue(self._to_slider(min(max(int(quality), 0), QUALITY_MAX)))

    def _moved(self, _position: int) -> None:
        self.value_label.setText(f"CQ {self.value()}")
        self.valueChanged.emit(self.value())


class OutputSection(CollapsibleSection):
    """See the module docstring; the widgets are public so the window can wire them."""

    def __init__(self) -> None:
        self.partner_box = QComboBox()
        self.partner_box.setToolTip("Second clip used by the dice and by modes that need one.")
        self.seed_box = QSpinBox()
        self.seed_box.setRange(0, 2**31 - 1)
        self.seed_box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.seed_box.setToolTip(
            "Random seed: the same recipe and seed always give the same video."
        )
        self.dice_button = QPushButton()
        self.dice_button.setObjectName("iconOnly")
        set_icon(self.dice_button, "dice-5")
        self.dice_button.setToolTip("New random seed")
        self.dice_button.setAccessibleName("New seed")
        self.codec_box = QComboBox()
        for key in CODECS:
            self.codec_box.addItem(CODEC_LABELS.get(key, key), key)
        self.quality_box = QualityField()
        self.output_edit = QLineEdit()
        self.output_edit.setReadOnly(True)
        self.output_edit.setPlaceholderText("open a clip first")
        self.output_edit.setAccessibleName("Output file")
        self.change_button = QPushButton("Change...")
        self.change_button.setToolTip("Choose where the full render is written")

        body = QWidget()
        body.setObjectName("plain")
        grid = QGridLayout(body)
        grid.setContentsMargins(0, SPACE_S, 0, 0)
        grid.setHorizontalSpacing(SPACE_M)
        grid.setVerticalSpacing(SPACE_S)
        grid.setColumnStretch(1, 1)
        seed_row = QHBoxLayout()
        seed_row.addWidget(self.seed_box, 1)
        seed_row.addWidget(self.dice_button)
        file_row = QHBoxLayout()
        file_row.addWidget(self.output_edit, 1)
        file_row.addWidget(self.change_button)
        rows: list[tuple[str, QWidget | QHBoxLayout]] = [
            ("Partner clip", self.partner_box),
            ("Seed", seed_row),
            ("Codec", self.codec_box),
            ("Quality", self.quality_box),
            ("Output file", file_row),
        ]
        for row, (label, field) in enumerate(rows):
            grid.addWidget(
                QLabel(label),
                row,
                0,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignTop
                if label == "Quality"
                else Qt.AlignmentFlag.AlignVCenter,
            )
            if isinstance(field, QWidget):
                grid.addWidget(field, row, 1)
            else:
                grid.addLayout(field, row, 1)
        super().__init__("Output", body, expanded=True)
        self.setObjectName("plain")

    def codec(self) -> str:
        """The selected codec's real key (``h264``...)."""
        return str(self.codec_box.currentData())

    def set_codec(self, key: str) -> None:
        index = self.codec_box.findData(key)
        if index >= 0:
            self.codec_box.setCurrentIndex(index)
