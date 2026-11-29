"""Self-contained cards for the AI Images tab, and the area that arranges them.

Every card is its own QWidget (a ``Card``) with a stable ``card_id``, so a future Swale card system
(drag to reorder, resize) can host them as they are. Until then ``CardArea`` places them: one column
on a normal window, two columns on a wide one (Model + Settings left, Prompt + Results right).

Forms inside a card use one layout for every model type: the label above its control, a short
plain-language line under it, and a sensible maximum width so fields never stretch across a wide
screen or get squeezed to the edge.
"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QBoxLayout, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from swale.ui.widgets import muted

FIELD_MAX = 640            # a control never gets wider than this (px)
TWO_COLUMNS_AT = 1240      # the card area switches to two columns from this width (px)
ONE_COLUMN_MAX = 980       # in one column the cards stop growing here


def help_label(text: str) -> QLabel:
    l = muted(text)
    l.setStyleSheet("font-size: 9.5pt;")
    l.setWordWrap(True)
    return l


class Field(QWidget):
    """Label on top, the control, then a small help line - the one form layout of the tab.

    The whole field is at most FIELD_MAX wide (the control can be narrower: ``max_width``), left-aligned,
    so its help line wraps at the width it is really shown at."""

    def __init__(self, label: str, control: QWidget | None, help_w: QWidget | None = None,
                 max_width: int | None = FIELD_MAX, parent=None):
        super().__init__(parent)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        body = QWidget()
        body.setMaximumWidth(max(FIELD_MAX, max_width or 0) if max_width else 16777215)
        outer.addWidget(body, 1)
        if max_width:
            outer.addStretch(0)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 2, 0, 4)
        lay.setSpacing(3)
        self.label = QLabel(label)
        self.label.setObjectName("fieldLabel")
        self.label.setStyleSheet("font-weight: 600;")
        lay.addWidget(self.label)
        self.control = control
        if control is not None:
            if max_width:
                control.setMaximumWidth(min(control.maximumWidth(), max_width))
            control.setSizePolicy(QSizePolicy.Expanding, control.sizePolicy().verticalPolicy())
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(control, 1)
            if max_width and max_width < FIELD_MAX:
                row.addStretch(0)
            lay.addLayout(row)
        self.help = help_w
        if help_w is not None:
            if isinstance(help_w, QLabel):
                help_w.setWordWrap(True)
            lay.addWidget(help_w)
        lay.addStretch(1)


class Card(QFrame):
    """One card: a title line (with room for buttons on the right) and its content."""

    def __init__(self, card_id: str, title: str = "", parent=None):
        super().__init__(parent)
        self.card_id = card_id
        self.setObjectName("card")
        self.setProperty("card_id", card_id)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(16, 12, 16, 14)
        self.lay.setSpacing(6)
        self.head = QHBoxLayout()
        self.head.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel(f"<b>{title}</b>") if title else None
        if self.title is not None:
            self.title.setStyleSheet("font-size: 11.5pt;")
            self.head.addWidget(self.title)
        self.head.addStretch(1)
        self.lay.addLayout(self.head)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

    def add(self, w: QWidget, stretch: int = 0) -> QWidget:
        self.lay.addWidget(w, stretch)
        return w

    def add_layout(self, l) -> None:
        self.lay.addLayout(l)

    def field(self, label: str, control: QWidget | None, help_w: QWidget | None = None,
              max_width: int | None = FIELD_MAX) -> Field:
        f = Field(label, control, help_w, max_width)
        self.lay.addWidget(f)
        return f

    def head_widget(self, w: QWidget) -> QWidget:
        self.head.addWidget(w)
        return w


class CardArea(QWidget):
    """Lays cards out in one or two columns, depending on the width it gets."""
    columnsChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._outer = QHBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._outer.setSpacing(14)
        self._cols = [QVBoxLayout(), QVBoxLayout()]
        for c in self._cols:
            c.setContentsMargins(0, 0, 0, 0)
            c.setSpacing(12)
            c.setDirection(QBoxLayout.TopToBottom)
            self._outer.addLayout(c, 1)
        self._outer.addStretch(0)
        self.cards: list[tuple[QWidget, int, int]] = []     # (card, wide column, order in one column)
        self.columns = 0
        self._arrange(1)

    def add_card(self, card: QWidget, wide_column: int, order: int) -> None:
        self.cards.append((card, wide_column, order))
        self._arrange(self.columns or 1, force=True)

    def card(self, card_id: str) -> QWidget | None:
        return next((c for c, _w, _o in self.cards if getattr(c, "card_id", None) == card_id), None)

    def _arrange(self, n: int, force: bool = False) -> None:
        if n == self.columns and not force:
            return
        for col in self._cols:
            # removeWidget deletes the layout item; a taken-but-kept item would keep the card's
            # size cache pointing at the old item and the card would be squeezed after it grows
            for c, _w, _o in self.cards:
                col.removeWidget(c)
            while col.count():
                it = col.takeAt(0)
                if it is not None and it.widget() is None:
                    shiboken6.delete(it)
        if n == 2:
            for side in (0, 1):
                for c, _w, _o in [x for x in self.cards if x[1] == side]:
                    self._cols[side].addWidget(c)
                self._cols[side].addStretch(1)
            self._outer.setStretch(0, 1)
            self._outer.setStretch(1, 1)
            self.setMaximumWidth(16777215)
        else:
            for c, _w, _o in sorted(self.cards, key=lambda x: x[2]):
                self._cols[0].addWidget(c)
            self._cols[0].addStretch(1)
            self._outer.setStretch(0, 1)
            self._outer.setStretch(1, 0)
        changed = n != self.columns
        self.columns = n
        for c, _w, _o in self.cards:
            c.setMaximumWidth(16777215 if n == 2 else ONE_COLUMN_MAX)
        if changed:
            self.columnsChanged.emit(n)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._arrange(2 if e.size().width() >= TWO_COLUMNS_AT else 1)
