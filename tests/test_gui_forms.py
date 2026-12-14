from __future__ import annotations

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QMimeData, QUrl  # noqa: E402
from PySide6.QtWidgets import QCheckBox, QComboBox, QSlider, QSpinBox  # noqa: E402

from moshpit_menagerie.gui.param_form import (  # noqa: E402
    FileField,
    NumberField,
    ParamForm,
    format_regions,
    humanize,
    parse_regions,
)
from moshpit_menagerie.modes.base import ParamError, all_modes, get_mode, param_specs  # noqa: E402


@pytest.fixture
def form(qtbot) -> ParamForm:  # type: ignore[no-untyped-def]
    widget = ParamForm()
    qtbot.addWidget(widget)
    return widget


@pytest.mark.parametrize("mode", [m.name for m in all_modes()])
def test_every_mode_gets_a_valid_form(form: ParamForm, mode: str) -> None:
    form.set_mode(mode)
    values = form.values()
    params_cls = get_mode(mode).Params
    assert set(values) == {s.name for s in param_specs(params_cls)}
    parsed = params_cls.from_dict({k: v for k, v in values.items() if v != ""})
    assert {k: v for k, v in parsed.to_dict().items() if k != "regions"} == {
        k: v for k, v in params_cls().to_dict().items() if k != "regions"
    }


def test_tooltips_come_from_doc(form: ParamForm) -> None:
    form.set_mode("bloom")
    specs = {s.name: s for s in param_specs(get_mode("bloom").Params)}
    for name, widget in form._fields.items():
        assert widget.toolTip() == specs[name].doc and specs[name].doc


def test_control_types_follow_annotations(form: ParamForm) -> None:
    form.set_mode("melt")
    assert isinstance(form._fields["gop"], NumberField) and isinstance(
        form._fields["keep_first_i"], QCheckBox
    )
    form.set_mode("vortex")
    assert isinstance(form._fields["type"], QComboBox) and isinstance(
        form._fields["strength"], NumberField
    )
    form.set_mode("cross_mosh")
    assert isinstance(form._fields["clip_b"], FileField)


def test_values_roundtrip_and_do_not_emit(form: ParamForm, qtbot) -> None:  # type: ignore[no-untyped-def]
    form.set_mode("vortex")
    seen: list[int] = []
    form.changed.connect(lambda: seen.append(1))
    form.set_values({"type": "saddle", "strength": -7.5, "falloff": 3.0, "regions": [[1.0, 2.5]]})
    assert not seen
    got = form.values()
    assert got["type"] == "saddle" and got["strength"] == -7.5 and got["regions"] == [[1.0, 2.5]]


def test_slider_and_spin_stay_in_sync_and_emit_once_per_edit(form: ParamForm, qtbot) -> None:  # type: ignore[no-untyped-def]
    form.set_mode("bloom")
    field = form._fields["repeats"]
    assert isinstance(field, NumberField)
    emitted: list[int] = []
    form.changed.connect(lambda: emitted.append(1))
    field.spin.setValue(250)
    assert field.slider.value() == pytest.approx(500, abs=3) and len(emitted) == 1
    field.slider.setValue(1000)
    assert field.spin.value() == 500 and form.values()["repeats"] == 500 and len(emitted) == 2
    assert isinstance(field.spin, QSpinBox) and isinstance(field.slider, QSlider)
    assert isinstance(form.values()["repeats"], int)


def test_float_fields_keep_their_range(form: ParamForm) -> None:
    form.set_mode("drift")
    field = form._fields["dx"]
    assert isinstance(field, NumberField)
    field.slider.setValue(0)
    assert field.value() == -64.0
    field.slider.setValue(1000)
    assert field.value() == 64.0


def test_regions_text_parses_and_reports_mistakes(form: ParamForm, qtbot) -> None:  # type: ignore[no-untyped-def]
    assert parse_regions("1.5:3, 6:8") == [[1.5, 3.0], [6.0, 8.0]]
    assert format_regions([[1.5, 3.0], [6.0, 8.0]]) == "1.5:3, 6:8"
    assert parse_regions("") == []
    for bad in ("3:1", "abc", "1:", "-1:2"):
        with pytest.raises(ParamError, match="Regions look like"):
            parse_regions(bad)
    form.set_mode("bloom")
    edit = form._fields["regions"]
    edit.setText("4:2")  # type: ignore[attr-defined]
    form._regions_typed()
    assert "Regions look like" in form._regions_error.text()
    with qtbot.waitSignal(form.regionsEdited) as blocker:
        edit.setText("1:2")  # type: ignore[attr-defined]
        form._regions_typed()
    assert blocker.args[0] == [[1.0, 2.0]] and form._regions_error.text() == ""


def test_timeline_regions_update_the_form_and_emit(form: ParamForm, qtbot) -> None:  # type: ignore[no-untyped-def]
    form.set_mode("bloom")
    with qtbot.waitSignal(form.changed):
        form.set_regions([[0.5, 1.5]])
    assert form.values()["regions"] == [[0.5, 1.5]]


def test_file_field_accepts_a_dropped_file(form: ParamForm, tmp_path, qtbot) -> None:  # type: ignore[no-untyped-def]
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QDropEvent

    form.set_mode("cross_mosh")
    field = form._fields["clip_b"]
    assert isinstance(field, FileField)
    clip = tmp_path / "b.mp4"
    clip.write_bytes(b"x")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(clip))])
    event = QDropEvent(
        QPointF(1, 1), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )  # fmt: skip
    with qtbot.waitSignal(form.changed):
        field.dropEvent(event)
    assert form.values()["clip_b"] == str(clip)


def test_reset_restores_defaults_and_clear_empties(form: ParamForm, qtbot) -> None:  # type: ignore[no-untyped-def]
    form.set_mode("bloom", {"repeats": 99, "regions": [[1, 2]]})
    with qtbot.waitSignal(form.changed):
        form.reset()
    assert form.values()["repeats"] == 30 and form.values()["regions"] == []
    form.clear()
    assert form.values() == {} and form.mode_name == ""
    form.set_mode("drift")  # rebuilding after clear must work (the error label is recreated)
    assert "dx" in form.values()


def test_humanize() -> None:
    assert humanize("mask_x0") == "Mask x0"
