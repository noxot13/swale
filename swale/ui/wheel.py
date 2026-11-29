"""Mouse wheel over dropdowns, number boxes and sliders (whole app).

Scrolling a page and landing on a dropdown used to stop the page and change the dropdown
instead. Now a dropdown / number box / slider only takes the wheel once it has been clicked
into (has keyboard focus); otherwise the wheel scrolls the page (the nearest scroll area
around it) and the value stays as it is. Lists, text boxes and scroll bars are unchanged.

``install(app)`` puts one event filter on the application, so every tab, add-on and dialog
gets the same behaviour - including controls created later. ``guard_wheel(root)`` does the
same for the controls under one widget only (kept for add-ons that ship their own copy).
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (QAbstractScrollArea, QAbstractSlider, QAbstractSpinBox, QApplication, QComboBox,
                               QLineEdit, QScrollBar, QWidget)

WHEEL_TYPES = (QComboBox, QAbstractSpinBox, QAbstractSlider)


def _control_of(obj) -> QWidget | None:
    """The dropdown / number box / slider an event target belongs to (or None)."""
    if not isinstance(obj, QWidget) or isinstance(obj, QScrollBar):
        return None
    if isinstance(obj, WHEEL_TYPES):
        return obj
    if isinstance(obj, QLineEdit):              # the text part of a number box / editable dropdown
        p = obj.parentWidget()
        if isinstance(p, (QAbstractSpinBox, QComboBox)):
            return p
    return None


def _scroll_area_of(w: QWidget) -> QAbstractScrollArea | None:
    a = w.parentWidget()
    while a is not None and not isinstance(a, QAbstractScrollArea):
        a = a.parentWidget()
    return a


def forward_wheel(control: QWidget, e) -> bool:
    """Hand a wheel event to the scroll area around `control`. Returns True (event handled)."""
    area = _scroll_area_of(control)
    if area is None:
        e.ignore()                 # nothing to scroll: Qt passes it on to the parent widgets
        return True
    vp = area.viewport()
    pos = QPointF(vp.mapFromGlobal(e.globalPosition().toPoint()))
    fwd = QWheelEvent(pos, e.globalPosition(), e.pixelDelta(), e.angleDelta(), e.buttons(),
                      e.modifiers(), e.phase(), e.inverted(), e.source())
    QApplication.sendEvent(vp, fwd)
    e.setAccepted(fwd.isAccepted())
    return True


class WheelGuard(QObject):
    def eventFilter(self, obj, e) -> bool:  # noqa: N802 - Qt name
        t = e.type()
        if t == QEvent.Wheel:
            c = _control_of(obj)
            if c is None:
                return False
            if c.focusPolicy() & Qt.WheelFocus == Qt.WheelFocus:
                c.setFocusPolicy(Qt.StrongFocus)          # the wheel must never give it focus
            if c.hasFocus():
                return False                               # clicked into: the wheel changes the value
            return forward_wheel(c, e)
        if t == QEvent.Polish and isinstance(obj, WHEEL_TYPES) and not isinstance(obj, QScrollBar):
            if obj.focusPolicy() & Qt.WheelFocus == Qt.WheelFocus:
                obj.setFocusPolicy(Qt.StrongFocus)
        return False


_APP_GUARD: WheelGuard | None = None
_LOCAL_GUARD: WheelGuard | None = None


def install(app: QApplication | None = None) -> WheelGuard | None:
    """Turn the wheel rule on for the whole application (safe to call more than once)."""
    global _APP_GUARD  # noqa: PLW0603
    app = app or QApplication.instance()
    if app is None:
        return None
    if _APP_GUARD is None:
        _APP_GUARD = WheelGuard()
    if not app.property("_swale_wheel_guard"):
        app.installEventFilter(_APP_GUARD)
        app.setProperty("_swale_wheel_guard", True)
        for w in app.allWidgets():                       # widgets made before install()
            if isinstance(w, WHEEL_TYPES) and not isinstance(w, QScrollBar) \
                    and w.focusPolicy() & Qt.WheelFocus == Qt.WheelFocus:
                w.setFocusPolicy(Qt.StrongFocus)
    return _APP_GUARD


def installed() -> bool:
    app = QApplication.instance()
    return bool(app and app.property("_swale_wheel_guard"))


def guard_wheel(root: QWidget) -> int:
    """Same rule for the controls under `root` only. Returns how many controls are guarded."""
    global _LOCAL_GUARD  # noqa: PLW0603
    if _LOCAL_GUARD is None:
        _LOCAL_GUARD = WheelGuard()
    n = 0
    for t in WHEEL_TYPES:
        for w in root.findChildren(t):
            if isinstance(w, QScrollBar):
                continue
            if not w.property("_swale_wheel_guard"):
                w.setFocusPolicy(Qt.StrongFocus)
                w.installEventFilter(_LOCAL_GUARD)
                for part in w.findChildren(QLineEdit):
                    part.installEventFilter(_LOCAL_GUARD)
                w.setProperty("_swale_wheel_guard", True)
            n += 1
    return n
