"""Cards for every tab, and the area that arranges them.

* ``Field``: the one form layout - the label above its control, a short help line under it, and a
  sensible maximum width so fields never stretch across a wide screen.
* ``Card``: a self-contained panel with a stable ``card_id``, a title line with a drag handle
  (⠿ - drag it to move the card; right-click it for Move up / down / other column / Reset layout)
  and a grip along the bottom edge to make the card taller (double-click the grip: automatic
  height again).
* ``CardArea``: one column on a normal window, two on a wide one, with a splitter between the
  columns (drag it to give one column more room). The order, the column widths and the card heights
  are remembered per tab (settings key ``card_layouts``); ``reset_layout()`` forgets them.
"""
from __future__ import annotations

import weakref

import shiboken6
from PySide6.QtCore import QEvent, QMimeData, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QPainter, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLayout, QMenu, QPushButton, QSizePolicy, QSplitter,
                               QVBoxLayout, QWidget)

from swale.theme import ACCENT, BORDER, MUTED
from swale.ui.widgets import h1, muted

FIELD_MAX = 640            # a control never gets wider than this (px)
TWO_COLUMNS_AT = 1240      # the card area switches to two columns from this width (px)
ONE_COLUMN_MAX = 980       # in one column the cards stop growing here
COLUMN_MIN = 380           # a column is never narrower than this in two-column mode
MIME = "application/x-swale-card"
SETTINGS_KEY = "card_layouts"


_AREAS: "weakref.WeakSet[CardArea]" = weakref.WeakSet()


class FlowLayout(QLayout):
    """A row of buttons that wraps onto the next line instead of squeezing the buttons when the card
    is narrow. ``addStretch()`` splits it like QHBoxLayout: what comes after sits on the right."""

    def __init__(self, parent=None, spacing: int = 6):
        super().__init__(parent)
        self._items: list = []
        self._right: list[bool] = []
        self._split = False
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)
        self._right.append(self._split)

    def addStretch(self, _stretch: int = 0) -> None:  # noqa: N802
        self._split = True

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i: int):  # noqa: N802
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i: int):  # noqa: N802
        if 0 <= i < len(self._items):
            self._right.pop(i)
            return self._items.pop(i)
        return None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, w: int) -> int:  # noqa: N802
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        w, h = 0, 0
        for it in self._items:
            if not it.isEmpty():
                hint = it.sizeHint()
                w += hint.width() + self.spacing()
                h = max(h, hint.height())
        return QSize(max(0, w - self.spacing()), h)

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for it in self._items:
            if not it.isEmpty():
                size = size.expandedTo(it.sizeHint())
        return size

    def _do(self, rect: QRect, test: bool) -> int:
        sp = self.spacing()
        lines: list[list[tuple[object, QSize, bool]]] = [[]]
        x = 0
        for it, right in zip(self._items, self._right):
            if it.isEmpty():
                continue
            hint = it.sizeHint()
            if lines[-1] and x + hint.width() > rect.width():
                lines.append([])
                x = 0
            lines[-1].append((it, hint, right))
            x += hint.width() + sp
        y = rect.y()
        for line in lines:
            if not line:
                continue
            lh = max(h.height() for _i, h, _r in line)
            if not test:
                x = rect.x()
                for it, hint, right in line:
                    if not right:
                        it.setGeometry(QRect(QPoint(x, y), hint))
                        x += hint.width() + sp
                rw = sum(h.width() for _i, h, r in line if r) + sp * (sum(1 for *_x, r in line if r) - 1)
                x = max(x, rect.x() + rect.width() - rw)
                for it, hint, right in line:
                    if right:
                        it.setGeometry(QRect(QPoint(x, y), hint))
                        x += hint.width() + sp
            y += lh + sp
        return max(0, y - sp - rect.y())


def help_label(text: str) -> QLabel:
    l = muted(text)
    l.setProperty("help", True)
    l.setStyleSheet("font-size: 9.5pt;")
    l.setWordWrap(True)
    return l


def field_label(text: str) -> QLabel:
    l = QLabel(text)
    l.setObjectName("fieldLabel")
    l.setStyleSheet("font-weight: 600;")
    return l


class Field(QWidget):
    """Label on top, the control (a widget or a layout), then a small help line.

    The whole field is at most FIELD_MAX wide (``max_width=None``: full width), left-aligned, so its
    help line wraps at the width it is really shown at."""

    def __init__(self, label: str, control=None, help_w: QWidget | str | None = None,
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
        self.body = body
        self.label = field_label(label)
        lay.addWidget(self.label)
        if not label:
            self.label.hide()
        self.control = control
        if isinstance(control, QWidget):
            if max_width:
                control.setMaximumWidth(min(control.maximumWidth(), max_width))
            control.setSizePolicy(QSizePolicy.Expanding, control.sizePolicy().verticalPolicy())
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(control, 1)
            if max_width and max_width < FIELD_MAX:
                row.addStretch(0)
            lay.addLayout(row)
        elif control is not None:                 # a layout (a row of controls)
            lay.addLayout(control)
        if isinstance(help_w, str):
            help_w = help_label(help_w)
        self.help = help_w
        if help_w is not None:
            if isinstance(help_w, QLabel):
                help_w.setWordWrap(True)
            lay.addWidget(help_w)
        lay.addStretch(1)

    def set_label(self, text: str) -> None:
        self.label.setText(text)
        self.label.setVisible(bool(text))


class _Handle(QLabel):
    """The ⠿ drag handle on a card's title line."""

    def __init__(self, card: "Card"):
        super().__init__("⠿")
        self.card = card
        self.setObjectName("cardHandle")
        self.setToolTip("Drag to move this card. Right-click for more.")
        self.setCursor(Qt.OpenHandCursor)
        self.setStyleSheet(f"color: {MUTED}; font-size: 13pt; padding: 0 4px 0 0;")
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda p: self.card.show_menu(self.mapToGlobal(p)))
        self._press: QPoint | None = None

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        self._press = None
        self.setCursor(Qt.OpenHandCursor)
        super().mouseReleaseEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._press is None or not (e.buttons() & Qt.LeftButton):
            return
        if (e.position().toPoint() - self._press).manhattanLength() < 6:
            return
        self._press = None
        self.setCursor(Qt.OpenHandCursor)
        self.card.start_drag()


class _Grip(QWidget):
    """Bottom edge of a card: drag to make the card taller or shorter; double-click = automatic."""

    def __init__(self, card: "Card"):
        super().__init__(card)
        self.card = card
        self.setObjectName("cardGrip")
        self.setFixedHeight(9)
        self.setCursor(Qt.SizeVerCursor)
        self.setToolTip("Drag to change the height of this card. Double-click: automatic height.")
        self._start: tuple[float, int] | None = None
        self._hover = False

    def enterEvent(self, e) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, e) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(ACCENT if self._hover or self._start else BORDER))
        cx, cy = self.width() // 2, self.height() // 2
        for dx in (-8, 0, 8):
            p.drawEllipse(QPoint(cx + dx, cy), 1.6, 1.6)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._start = (e.globalPosition().y(), self.card.height())

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._start is None:
            return
        y0, h0 = self._start
        self.card.set_user_height(int(h0 + e.globalPosition().y() - y0), save=False)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if self._start is not None:
            self._start = None
            self.update()
            self.card.height_changed.emit(self.card.card_id)

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        self.card.set_user_height(None, save=False)
        self.card.height_changed.emit(self.card.card_id)


class Card(QFrame):
    """One card: a title line (drag handle, title, room for buttons on the right) and its content."""
    height_changed = Signal(str)

    def __init__(self, card_id: str, title: str = "", parent=None, grow: bool = False):
        super().__init__(parent)
        self.card_id = card_id
        self.grow = grow                       # takes the spare height of its column
        self.area: CardArea | None = None
        self.user_height: int | None = None
        self.setObjectName("card")
        self.setProperty("card_id", card_id)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        inner = QWidget()
        inner.setObjectName("cardBody")
        inner.setAttribute(Qt.WA_TranslucentBackground)
        outer.addWidget(inner, 1)
        self.lay = QVBoxLayout(inner)
        self.lay.setContentsMargins(16, 12, 16, 4)
        self.lay.setSpacing(6)
        self.head = QHBoxLayout()
        self.head.setContentsMargins(0, 0, 0, 0)
        self.head.setSpacing(6)
        self.handle = _Handle(self)
        self.handle.hide()                     # shown once a CardArea hosts the card
        self.head.addWidget(self.handle)
        self.title = QLabel(f"<b>{title}</b>") if title else None
        if self.title is not None:
            self.title.setStyleSheet("font-size: 11.5pt;")
            self.head.addWidget(self.title)
        self.head.addStretch(1)
        self.lay.addLayout(self.head)
        self.grip = _Grip(self)
        self.grip.hide()
        outer.addWidget(self.grip)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

    # ---- content
    def add(self, w: QWidget, stretch: int = 0) -> QWidget:
        self.lay.addWidget(w, stretch)
        return w

    def add_layout(self, l, stretch: int = 0) -> None:
        self.lay.addLayout(l, stretch)

    def field(self, label: str, control=None, help_w=None, max_width: int | None = FIELD_MAX) -> Field:
        f = Field(label, control, help_w, max_width)
        self.lay.addWidget(f)
        return f

    def head_widget(self, w: QWidget) -> QWidget:
        self.head.addWidget(w)
        return w

    def set_title(self, text: str) -> None:
        if self.title is not None:
            self.title.setText(f"<b>{text}</b>")

    # ---- hosting / height
    def hosted(self, area: "CardArea") -> None:
        self.area = area
        self.handle.show()
        self.grip.show()

    def natural_min(self) -> int:
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        return self.minimumSizeHint().height()

    def set_user_height(self, h: int | None, save: bool = True) -> None:
        if h is None:
            self.user_height = None
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
        else:
            lo = self.layout().minimumSize().height() if self.layout() else 0
            self.user_height = max(int(h), lo, 60)
            self.setFixedHeight(self.user_height)
        if save:
            self.height_changed.emit(self.card_id)

    def event(self, e) -> bool:
        if e.type() == QEvent.LayoutRequest and self.user_height is not None:
            lo = self.layout().minimumSize().height()
            if self.height() < lo:            # content grew (e.g. "Advanced" opened): never clip it
                self.setFixedHeight(lo)
        return super().event(e)

    # ---- moving
    def start_drag(self) -> None:
        if self.area is None:
            return
        drag = QDrag(self)
        md = QMimeData()
        md.setData(MIME, self.card_id.encode())
        drag.setMimeData(md)
        pm = self.grab()
        if pm.width() > 420:
            pm = pm.scaledToWidth(420, Qt.SmoothTransformation)
        faded = QPixmap(pm.size())
        faded.fill(Qt.transparent)
        p = QPainter(faded)
        p.setOpacity(0.75)
        p.drawPixmap(0, 0, pm)
        p.end()
        drag.setPixmap(faded)
        drag.setHotSpot(QPoint(20, 14))
        self.area.drag_started(self)
        drag.exec(Qt.MoveAction)
        if self.area is not None:
            self.area.drag_finished()

    def show_menu(self, global_pos: QPoint) -> None:
        if self.area is None:
            return
        m = self.area.card_menu(self)
        m.exec(global_pos)


class _Column(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("cardColumn")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(12)


class CardArea(QWidget):
    """Lays cards out in one or two columns, depending on the width it gets.

    `key` names the layout in the settings (``card_layouts[key]``); without settings nothing is
    remembered. ``add_card(card, wide_column, order)``: the column in two-column mode and the
    position in one-column mode, used until the user moves the card."""
    columnsChanged = Signal(int)
    layoutChanged = Signal()

    def __init__(self, key: str = "", settings=None, parent=None):
        super().__init__(parent)
        self.key = key
        self.s = settings
        self.setAcceptDrops(True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setObjectName("cardSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(14)
        self.cols = [_Column(), _Column()]
        for c in self.cols:
            self.splitter.addWidget(c)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.splitterMoved.connect(self._split_moved)
        lay.addWidget(self.splitter, 1)
        self.cards: list[tuple[Card, int, int]] = []        # (card, wide column, order in one column)
        self.columns = 0
        self._dragging: Card | None = None
        self._indicator = QFrame(self)
        self._indicator.setObjectName("dropLine")
        self._indicator.setStyleSheet(f"background: {ACCENT}; border-radius: 2px;")
        self._indicator.hide()
        self._target: tuple[int, int] | None = None
        self._restoring = False
        self._arrange(1, force=True)
        _AREAS.add(self)

    # ---- settings
    def _all_state(self) -> dict:
        if self.s is None or not self.key:
            return {}
        d = self.s.get(SETTINGS_KEY) or {}
        return d if isinstance(d, dict) else {}

    def state(self) -> dict:
        st = self._all_state().get(self.key) or {}
        return st if isinstance(st, dict) else {}

    def _save_state(self, st: dict) -> None:
        if self.s is None or not self.key:
            return
        d = dict(self._all_state())
        if st:
            d[self.key] = st
        else:
            d.pop(self.key, None)
        self.s.set(SETTINGS_KEY, d)
        self.layoutChanged.emit()

    def _update_state(self, **kw) -> None:
        st = dict(self.state())
        for k, v in kw.items():
            if v is None:
                st.pop(k, None)
            else:
                st[k] = v
        self._save_state(st)

    # ---- cards
    def add_card(self, card: Card, wide_column: int = 0, order: int | None = None) -> Card:
        if order is None:
            order = (max((o for _c, _w, o in self.cards), default=0) + 10)
        self.cards.append((card, 1 if wide_column else 0, order))
        if isinstance(card, Card):
            card.hosted(self)
            card.height_changed.connect(self._height_changed)
            h = (self.state().get("heights") or {}).get(card.card_id)
            if isinstance(h, int) and h > 0:
                card.set_user_height(h, save=False)
        self._arrange(self.columns or 1, force=True)
        return card

    def card(self, card_id: str) -> Card | None:
        return next((c for c, _w, _o in self.cards if getattr(c, "card_id", None) == card_id), None)

    def ids(self) -> list[str]:
        return [c.card_id for c, _w, _o in self.cards]

    def _default_wide(self) -> list[list[str]]:
        out: list[list[str]] = [[], []]
        for c, w, o in sorted(self.cards, key=lambda x: x[2]):
            out[w].append(c.card_id)
        return out

    def _default_narrow(self) -> list[str]:
        return [c.card_id for c, _w, _o in sorted(self.cards, key=lambda x: x[2])]

    def wide_order(self) -> list[list[str]]:
        saved = self.state().get("wide")
        ids = set(self.ids())
        if not (isinstance(saved, list) and len(saved) == 2):
            return self._default_wide()
        out = [[i for i in col if i in ids] for col in saved if isinstance(col, list)]
        if len(out) != 2:
            return self._default_wide()
        placed = set(out[0]) | set(out[1])
        dflt = self._default_wide()
        for side in (0, 1):                     # cards the saved layout doesn't know (new in an update)
            for i in dflt[side]:
                if i not in placed:
                    pos = dflt[side].index(i)
                    out[side].insert(min(pos, len(out[side])), i)
        return out

    def narrow_order(self) -> list[str]:
        saved = self.state().get("narrow")
        ids = set(self.ids())
        if not isinstance(saved, list):
            return self._default_narrow()
        out = [i for i in saved if i in ids]
        dflt = self._default_narrow()
        for i in dflt:
            if i not in out:
                out.insert(min(dflt.index(i), len(out)), i)
        return out

    def order(self) -> list[list[str]]:
        """Current order: [[col 0 ids], [col 1 ids]] (one-column mode: everything in col 0)."""
        return self.wide_order() if self.columns == 2 else [self.narrow_order(), []]

    # ---- arranging
    def _clear(self) -> None:
        for col in self.cols:
            for c, _w, _o in self.cards:
                col.lay.removeWidget(c)
            while col.lay.count():
                it = col.lay.takeAt(0)
                if it is not None and it.widget() is None:
                    shiboken6.delete(it)

    def _fill(self, col: _Column, ids: list[str]) -> None:
        grow = False
        for i in ids:
            c = self.card(i)
            if c is None:
                continue
            g = bool(getattr(c, "grow", False)) and c.user_height is None
            grow = grow or g
            col.lay.addWidget(c, 1 if g else 0)
        if not grow:
            col.lay.addStretch(1)

    def _arrange(self, n: int, force: bool = False) -> None:
        if n == self.columns and not force:
            return
        changed = n != self.columns
        self._clear()
        if n == 2:
            wide = self.wide_order()
            self._fill(self.cols[0], wide[0])
            self._fill(self.cols[1], wide[1])
            self.cols[1].show()
            for c in self.cols:
                c.setMinimumWidth(COLUMN_MIN)
        else:
            self._fill(self.cols[0], self.narrow_order())
            self.cols[1].hide()
            self.cols[0].setMinimumWidth(0)
        self.columns = n
        for c, _w, _o in self.cards:
            c.setMaximumWidth(16777215 if n == 2 else ONE_COLUMN_MAX)
        if n == 2 and changed:
            self._restore_split()
        if changed:
            self.columnsChanged.emit(n)

    def relayout(self) -> None:
        self._arrange(self.columns or 1, force=True)

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._arrange(2 if e.size().width() >= TWO_COLUMNS_AT else 1)

    # ---- the column splitter
    def _restore_split(self) -> None:
        sp = self.state().get("split")
        total = max(1, self.width() - self.splitter.handleWidth())
        self._restoring = True
        if isinstance(sp, list) and len(sp) == 2 and all(isinstance(x, (int, float)) for x in sp) and sum(sp) > 0:
            a = int(total * sp[0] / (sp[0] + sp[1]))
            self.splitter.setSizes([a, total - a])
        else:
            self.splitter.setSizes([total // 2, total - total // 2])
        self._restoring = False

    def _split_moved(self, *_a) -> None:
        if self._restoring or self.columns != 2:
            return
        sizes = self.splitter.sizes()
        if sum(sizes) > 0:
            self._update_state(split=[round(sizes[0] / sum(sizes), 4), round(sizes[1] / sum(sizes), 4)])

    def set_split(self, left_fraction: float) -> None:
        total = max(1, sum(self.splitter.sizes()))
        a = int(total * left_fraction)
        self.splitter.setSizes([a, total - a])
        self._split_moved()

    # ---- moving cards
    def move_card(self, card_id: str, column: int, index: int) -> None:
        """Put a card at `index` of `column` (in the current one- or two-column mode) and remember it."""
        if self.card(card_id) is None:
            return
        if self.columns == 2:
            wide = [list(c) for c in self.wide_order()]
            for col in wide:
                if card_id in col:
                    col.remove(card_id)
            col = wide[1 if column else 0]
            col.insert(max(0, min(index, len(col))), card_id)
            self._update_state(wide=wide)
        else:
            narrow = [i for i in self.narrow_order() if i != card_id]
            narrow.insert(max(0, min(index, len(narrow))), card_id)
            self._update_state(narrow=narrow)
        self.relayout()

    def position_of(self, card_id: str) -> tuple[int, int]:
        for ci, col in enumerate(self.order()):
            if card_id in col:
                return ci, col.index(card_id)
        return 0, 0

    def card_menu(self, card: Card) -> QMenu:
        m = QMenu(self)
        col, idx = self.position_of(card.card_id)
        n = len(self.order()[col])
        up = m.addAction("Move up")
        up.setEnabled(idx > 0)
        up.triggered.connect(lambda: self.move_card(card.card_id, col, idx - 1))
        down = m.addAction("Move down")
        down.setEnabled(idx < n - 1)
        down.triggered.connect(lambda: self.move_card(card.card_id, col, idx + 1))
        if self.columns == 2:
            other = m.addAction("Move to the " + ("left" if col else "right") + " column")
            other.triggered.connect(lambda: self.move_card(card.card_id, 1 - col, 10_000))
        m.addSeparator()
        if card.user_height is not None:
            auto = m.addAction("Automatic height")
            auto.triggered.connect(lambda: card.set_user_height(None))
        r = m.addAction("Reset layout")
        r.triggered.connect(self.reset_layout)
        return m

    def reset_layout(self) -> None:
        self._save_state({})
        for c, _w, _o in self.cards:
            c.set_user_height(None, save=False)
        self.relayout()
        if self.columns == 2:
            self._restore_split()

    def _height_changed(self, card_id: str) -> None:
        c = self.card(card_id)
        if c is None:
            return
        hs = dict(self.state().get("heights") or {})
        if c.user_height is None:
            hs.pop(card_id, None)
        else:
            hs[card_id] = int(c.user_height)
        self._update_state(heights=hs or None)
        self.relayout()

    # ---- drag & drop
    def drag_started(self, card: Card) -> None:
        self._dragging = card

    def drag_finished(self) -> None:
        self._dragging = None
        self._indicator.hide()

    def target_for(self, pos: QPoint, card_id: str = "") -> tuple[int, int]:
        """(column, index) a card dropped at `pos` (area coordinates) goes to."""
        col = 0
        if self.columns == 2:
            x1 = self.cols[1].mapTo(self, QPoint(0, 0)).x()
            col = 1 if pos.x() >= x1 - self.splitter.handleWidth() // 2 else 0
        ids = [i for i in self.order()[col] if i != card_id]
        idx = len(ids)
        for k, i in enumerate(ids):
            c = self.card(i)
            if c is None or not c.isVisible():
                continue
            top = c.mapTo(self, QPoint(0, 0)).y()
            if pos.y() < top + c.height() / 2:
                idx = k
                break
        return col, idx

    def _show_indicator(self, col: int, idx: int, card_id: str) -> None:
        colw = self.cols[col]
        ids = [i for i in self.order()[col] if i != card_id and self.card(i) and self.card(i).isVisible()]
        x = colw.mapTo(self, QPoint(0, 0)).x()
        w = colw.width()
        if idx < len(ids):
            y = self.card(ids[idx]).mapTo(self, QPoint(0, 0)).y() - 8
        elif ids:
            last = self.card(ids[-1])
            y = last.mapTo(self, QPoint(0, 0)).y() + last.height() + 4
        else:
            y = colw.mapTo(self, QPoint(0, 0)).y()
        self._indicator.setGeometry(x, max(0, y), w, 4)
        self._indicator.show()
        self._indicator.raise_()

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:  # noqa: N802
        if not e.mimeData().hasFormat(MIME):
            e.ignore()
            return
        cid = bytes(e.mimeData().data(MIME)).decode()
        col, idx = self.target_for(e.position().toPoint(), cid)
        self._target = (col, idx)
        self._show_indicator(col, idx, cid)
        e.acceptProposedAction()

    def dragLeaveEvent(self, e) -> None:  # noqa: N802
        self._indicator.hide()

    def dropEvent(self, e) -> None:  # noqa: N802
        self._indicator.hide()
        if not e.mimeData().hasFormat(MIME):
            e.ignore()
            return
        cid = bytes(e.mimeData().data(MIME)).decode()
        col, idx = self.target_for(e.position().toPoint(), cid)
        self.move_card(cid, col, idx)
        e.acceptProposedAction()


class TabHeader(QWidget):
    """A tab's title and one-line description, with a "Reset layout" button on the right."""

    def __init__(self, title: str, text: str = "", areas: list[CardArea] | None = None, parent=None):
        super().__init__(parent)
        self.areas = list(areas or [])
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        left = QVBoxLayout()
        left.setSpacing(4)
        self.title = h1(title)
        left.addWidget(self.title)
        self.text = muted(text) if text else None
        if self.text is not None:
            left.addWidget(self.text)
        lay.addLayout(left, 1)
        self.btn_reset = QPushButton("Reset layout")
        self.btn_reset.setObjectName("rowbtn")
        self.btn_reset.setToolTip("Put the cards of this page back in their original places and sizes.")
        self.btn_reset.clicked.connect(self.reset)
        lay.addWidget(self.btn_reset, 0, Qt.AlignTop)

    def add_area(self, area: CardArea) -> None:
        self.areas.append(area)

    def reset(self) -> None:
        for a in self.areas:
            a.reset_layout()


def live_areas() -> list[CardArea]:
    out = []
    for a in list(_AREAS):
        try:
            a.objectName()
            out.append(a)
        except RuntimeError:            # deleted on the C++ side
            _AREAS.discard(a)
    return out


def reset_all_layouts(settings) -> int:
    """Every tab back to its original layout (open tabs right away). Returns how many areas reset."""
    areas = live_areas()
    for a in areas:
        a.reset_layout()
    settings.set(SETTINGS_KEY, {})
    return len(areas)
