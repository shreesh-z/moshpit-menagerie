"""Keep single-key shortcuts from firing while the user types or navigates in a field.

The window's shortcuts (Space, B, P, R, D, M, Left, Right) have no modifier, so they would also
fire while a combo box has focus (type-ahead search, Space opens it) or a list is being
browsed.  Text fields already protect themselves; this guard answers Qt's *ShortcutOverride*
question ("does the focused widget want this key?") with yes for every widget that uses plain
keys for its own purposes, so the key reaches the widget and the shortcut stays silent.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

TYPING_WIDGETS = (QLineEdit, QAbstractSpinBox, QComboBox, QPlainTextEdit, QTextEdit)
NAVIGATING_WIDGETS = (QAbstractItemView, QAbstractSlider)
MODIFIERS = (
    Qt.KeyboardModifier.ControlModifier
    | Qt.KeyboardModifier.AltModifier
    | Qt.KeyboardModifier.MetaModifier
)


def wants_plain_key(widget: QWidget | None, event: QKeyEvent) -> bool:
    """Whether ``widget`` should get this unmodified key instead of a window shortcut."""
    if widget is None or event.modifiers() & MODIFIERS:
        return False
    if isinstance(widget, TYPING_WIDGETS + NAVIGATING_WIDGETS):
        return True
    # A focused button needs Space (and Return) to be pressed; other keys can stay shortcuts.
    return isinstance(widget, QAbstractButton) and event.key() in (
        Qt.Key.Key_Space,
        Qt.Key.Key_Return,
        Qt.Key.Key_Enter,
    )


class SingleKeyGuard(QObject):
    """Application-wide event filter; install with :meth:`install`."""

    def install(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def uninstall(self) -> None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802 (Qt API)
        if event.type() == QEvent.Type.ShortcutOverride and isinstance(event, QKeyEvent):
            focus = QApplication.focusWidget()
            if obj is focus and wants_plain_key(focus, event):
                event.accept()  # "the focused widget wants this key": no shortcut fires
                return True
        return False
