"""A parameter form generated from a mode's :class:`ModeParams` dataclass.

Each field becomes the right control from its annotation, with the ``Doc`` text as tooltip:

* ``Range`` numbers  -> slider + spin box (kept in sync)
* ``bool``           -> check box
* ``Choice``         -> combo box
* ``FilePath``       -> line edit + Browse button (also accepts dropped files)
* ``regions``        -> text such as ``1.5:3, 6:8`` (also edited by dragging on the timeline)

The form never knows about modes beyond ``param_specs``; it emits :attr:`ParamForm.changed`
on every edit and the window debounces that into a preview render.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QWidget,
)

from moshpit_menagerie.modes.base import ParamError, ParamSpec, get_mode, param_specs

SLIDER_STEPS = 1000


def humanize(name: str) -> str:
    """``mask_x0`` -> ``Mask x0``."""
    return name.replace("_", " ").capitalize()


def format_regions(regions: list[list[float]] | tuple[tuple[float, float], ...]) -> str:
    """``[[1, 2.5]]`` -> ``"1:2.5"``."""
    return ", ".join(f"{a:g}:{b:g}" for a, b in regions)


def parse_regions(text: str) -> list[list[float]]:
    """Parse ``"1:2.5, 4:6"``; raises :class:`ParamError` with a hint on bad input."""
    regions: list[list[float]] = []
    for part in filter(None, (p.strip() for p in text.replace(";", ",").split(","))):
        start, sep, end = part.partition(":")
        try:
            a, b = float(start), float(end)
        except ValueError:
            a = b = -1.0
        if not sep or not 0 <= a < b:
            raise ParamError(
                f"Regions look like 1.5:3, 6:8 (seconds, start before end); got {part!r}."
            )
        regions.append([a, b])
    return regions


class NumberField(QWidget):
    """Slider + spin box for a ranged int or float."""

    valueChanged = Signal(object)

    def __init__(self, spec: ParamSpec) -> None:
        super().__init__()
        assert spec.range is not None
        self.is_int = spec.type is int
        self.lo, self.hi = spec.range.lo, spec.range.hi
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.spin: QSpinBox | QDoubleSpinBox
        if self.is_int:
            self.spin = QSpinBox()
            self.spin.setRange(int(self.lo), int(self.hi))
        else:
            self.spin = QDoubleSpinBox()
            self.spin.setRange(self.lo, self.hi)
            self.spin.setDecimals(3)
            self.spin.setSingleStep((self.hi - self.lo) / 100)
        self.slider.setRange(0, SLIDER_STEPS)
        self.slider.setMinimumHeight(32)
        self.spin.setMinimumWidth(110)
        self.spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)  # the slider steps it
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.spin)
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)
        self.set_value(spec.default if spec.default is not None else self.lo)

    def value(self) -> int | float:
        return int(self.spin.value()) if self.is_int else float(self.spin.value())

    def set_value(self, value: float) -> None:
        self._sync(value)

    def _sync(self, value: float, *, from_slider: bool = False) -> None:
        self.spin.blockSignals(True)
        self.slider.blockSignals(True)
        if isinstance(self.spin, QSpinBox):
            self.spin.setValue(int(round(value)))
        else:
            self.spin.setValue(float(value))
        if not from_slider:
            span = (self.hi - self.lo) or 1.0
            self.slider.setValue(int(round((float(value) - self.lo) / span * SLIDER_STEPS)))
        self.spin.blockSignals(False)
        self.slider.blockSignals(False)

    def _from_slider(self, position: int) -> None:
        value = self.lo + position / SLIDER_STEPS * (self.hi - self.lo)
        self._sync(value, from_slider=True)
        self.valueChanged.emit(self.value())

    def _from_spin(self, value: float) -> None:
        self._sync(value)
        self.valueChanged.emit(self.value())


class FileField(QWidget):
    """Path line edit + Browse; accepts a dropped file (e.g. from the media bin)."""

    valueChanged = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("drop a file here, or Browse...")
        browse = QPushButton("Browse...")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.edit, 1)
        layout.addWidget(browse)
        self.setAcceptDrops(True)
        self.edit.editingFinished.connect(lambda: self.valueChanged.emit(self.value()))
        browse.clicked.connect(self._browse)

    def value(self) -> str:
        return self.edit.text().strip()

    def set_value(self, value: str) -> None:
        self.edit.setText(value)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a file", self.value())
        if path:
            self.set_value(path)
            self.valueChanged.emit(path)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 (Qt API)
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 (Qt API)
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            self.set_value(urls[0].toLocalFile())
            self.valueChanged.emit(self.value())


class ParamForm(QWidget):
    """Controls for the parameters of one mode; see the module docstring."""

    changed = Signal()
    regionsEdited = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self._layout = QFormLayout(self)
        self._layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self._layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._fields: dict[str, QWidget] = {}
        self._specs: dict[str, ParamSpec] = {}
        self._regions_error = self._new_error_label()
        self.mode_name = ""
        self._last_regions: list[list[float]] = []
        self.show_empty()

    @staticmethod
    def _new_error_label() -> QLabel:
        label = QLabel("")
        label.setObjectName("bad")
        label.setWordWrap(True)
        return label

    # ------------------------------------------------------------------- building

    def set_mode(self, mode_name: str, values: dict[str, Any] | None = None) -> None:
        """Rebuild the form for ``mode_name`` and fill in ``values`` (defaults if omitted)."""
        self.clear()
        self.mode_name = mode_name
        for spec in param_specs(get_mode(mode_name).Params):
            widget = self._make_field(spec)
            self._fields[spec.name] = widget
            self._specs[spec.name] = spec
            label = QLabel(humanize(spec.name))
            label.setToolTip(spec.doc)
            widget.setToolTip(spec.doc)
            label.setBuddy(widget)
            self._layout.addRow(label, widget)
        self._layout.addRow("", self._regions_error)
        self.set_values(values or {})

    def _make_field(self, spec: ParamSpec) -> QWidget:
        if spec.name == "regions":
            edit = QLineEdit()
            edit.setPlaceholderText("whole clip; or e.g. 1.5:3, 6:8")
            edit.editingFinished.connect(self._regions_typed)
            return edit
        if spec.choices:
            combo = QComboBox()
            combo.addItems(spec.choices)
            combo.currentTextChanged.connect(lambda _t: self.changed.emit())
            return combo
        if spec.type is bool:
            box = QCheckBox()
            box.toggled.connect(lambda _c: self.changed.emit())
            return box
        if spec.is_file:
            file_field = FileField()
            file_field.valueChanged.connect(lambda _v: self.changed.emit())
            return file_field
        if spec.range is not None and spec.type in (int, float):
            number = NumberField(spec)
            number.valueChanged.connect(lambda _v: self.changed.emit())
            return number
        text = QLineEdit()
        text.editingFinished.connect(self.changed.emit)
        return text

    # --------------------------------------------------------------------- values

    def values(self) -> dict[str, Any]:
        """Current values as plain Python (``regions`` as ``[[a, b], ...]``)."""
        out: dict[str, Any] = {}
        for name, widget in self._fields.items():
            out[name] = self._read(name, widget)
        return out

    def _read(self, name: str, widget: QWidget) -> Any:
        if name == "regions":
            try:
                return parse_regions(widget.text())  # type: ignore[attr-defined]
            except ParamError:
                return self._last_regions
        if isinstance(widget, NumberField):
            return widget.value()
        if isinstance(widget, FileField):
            return widget.value()
        if isinstance(widget, QComboBox):
            return widget.currentText()
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        return widget.text()  # type: ignore[attr-defined]

    def set_values(self, values: dict[str, Any]) -> None:
        """Show ``values`` (missing keys keep their defaults) without emitting ``changed``."""
        for name, widget in self._fields.items():
            spec = self._specs[name]
            value = values.get(name, spec.default)
            widget.blockSignals(True)
            if name == "regions":
                self._last_regions = [list(r) for r in value or []]
                widget.setText(format_regions(self._last_regions))  # type: ignore[attr-defined]
            elif isinstance(widget, NumberField):
                widget.set_value(float(value if value is not None else widget.lo))
            elif isinstance(widget, FileField):
                widget.set_value(str(value or ""))
            elif isinstance(widget, QComboBox):
                widget.setCurrentText(str(value))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            else:
                widget.setText("" if value is None else str(value))  # type: ignore[attr-defined]
            widget.blockSignals(False)
        self._regions_error.setText("")

    def set_regions(self, regions: list[list[float]]) -> None:
        """Update just the regions (from the timeline); emits ``changed``."""
        widget = self._fields.get("regions")
        if widget is None:
            return
        self._last_regions = [list(r) for r in regions]
        widget.setText(format_regions(self._last_regions))  # type: ignore[attr-defined]
        self._regions_error.setText("")
        self.changed.emit()

    def reset(self) -> None:
        """Back to every parameter's default."""
        self.set_values({})
        self.changed.emit()

    def clear(self) -> None:
        """Remove all controls (no step selected)."""
        while self._layout.rowCount():
            self._layout.removeRow(0)  # this deletes the row's widgets, including the error label
        self._regions_error = self._new_error_label()
        self._fields.clear()
        self._specs.clear()
        self.mode_name = ""

    def show_empty(self) -> None:
        """Clear the form and say why it is empty (no step selected)."""
        self.clear()
        hint = QLabel("Add a step above, or select one in the list, to edit its parameters.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        self._layout.addRow(hint)

    def has_regions(self) -> bool:
        return "regions" in self._fields

    def _regions_typed(self) -> None:
        widget = self._fields["regions"]
        try:
            regions = parse_regions(widget.text())  # type: ignore[attr-defined]
        except ParamError as exc:
            self._regions_error.setText(str(exc))
            return
        self._regions_error.setText("")
        if regions != self._last_regions:
            self._last_regions = regions
            self.regionsEdited.emit(regions)
            self.changed.emit()
