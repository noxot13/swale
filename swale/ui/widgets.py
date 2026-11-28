"""Small reusable widgets."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                               QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from swale.platform import get_platform
from swale.theme import ACCENT, MUTED


def open_folder(path: str) -> None:
    p = Path(path).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    get_platform().open_path(str(p))


def h1(text: str) -> QLabel:
    l = QLabel(text)
    l.setObjectName("h1")
    return l


def muted(text: str) -> QLabel:
    l = QLabel(text)
    l.setObjectName("muted")
    l.setWordWrap(True)
    return l


def card() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(14, 12, 14, 12)
    lay.setSpacing(8)
    return f, lay


def primary(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("primary")
    b.setCursor(Qt.PointingHandCursor)
    return b


class Collapsible(QWidget):
    toggled = Signal(bool)

    def __init__(self, title: str, content: QWidget, open_: bool = False, parent=None):
        super().__init__(parent)
        self._title = title
        self.btn = QToolButton()
        self.btn.setObjectName("collapser")
        self.btn.setCheckable(True)
        self.btn.setCursor(Qt.PointingHandCursor)
        self.content = content
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(self.btn, 0, Qt.AlignLeft)
        lay.addWidget(content)
        self.btn.toggled.connect(self._set)
        self.btn.setChecked(open_)
        self._set(open_)

    def _set(self, on: bool) -> None:
        self.btn.setText(("▾  " if on else "▸  ") + self._title)
        self.content.setVisible(on)
        self.toggled.emit(on)

    def set_open(self, on: bool) -> None:
        self.btn.setChecked(on)

    def is_open(self) -> bool:
        return self.btn.isChecked()


class FolderPicker(QWidget):
    changed = Signal(str)

    def __init__(self, path: str = "", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(path)
        b = QPushButton("Browse…")
        o = QPushButton("Open")
        b.clicked.connect(self._browse)
        o.clicked.connect(lambda: open_folder(self.path() or str(Path.home())))
        self.edit.editingFinished.connect(lambda: self.changed.emit(self.path()))
        lay.addWidget(self.edit, 1)
        lay.addWidget(b)
        lay.addWidget(o)

    def path(self) -> str:
        return self.edit.text().strip()

    def set_path(self, p: str) -> None:
        self.edit.setText(p)

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose folder", self.path() or str(Path.home()))
        if d:
            self.edit.setText(d)
            self.changed.emit(d)


class RawLog(QWidget):
    """Collapsible 'Show raw log' panel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(3000)
        self.text.setMinimumHeight(120)
        f = self.text.font()
        f.setFamily("monospace")
        f.setPointSizeF(9)
        self.text.setFont(f)
        self.box = Collapsible("Show raw log", self.text, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.box)

    def append(self, line: str) -> None:
        self.text.appendPlainText(line)


class LevelMeter(QWidget):
    """Horizontal dBFS meter (-60..0)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.db = -120.0
        self.threshold = -50.0
        self.setMinimumHeight(14)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_level(self, db: float) -> None:
        self.db = db
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(0, 0, -1, -1)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#242a30"))
        p.drawRoundedRect(r, 6, 6)
        frac = max(0.0, min(1.0, (self.db + 60) / 60))
        if frac > 0:
            fill = r.adjusted(0, 0, -int(r.width() * (1 - frac)), 0)
            col = QColor(ACCENT) if self.db < -6 else QColor("#e0a23c")
            p.setBrush(col)
            p.drawRoundedRect(fill, 6, 6)
        x = r.left() + int(r.width() * max(0.0, min(1.0, (self.threshold + 60) / 60)))
        p.setPen(QColor(MUTED))
        p.drawLine(x, r.top(), x, r.bottom())
