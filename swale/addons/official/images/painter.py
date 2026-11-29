"""Paint the area to change (inpainting): a simple brush on top of the picture.

The mask is kept at the picture's full size (white = make this part again, black = keep) and saved
as a PNG next to Swale's other AI Images data, so it can be edited again later.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton, QSlider, QVBoxLayout,
                               QWidget)

from swale.paths import data_dir

from .cards import help_label

OVERLAY = QColor(92, 200, 176, 120)          # Swale's teal, see-through


def alpha_of(gray: QImage) -> QImage:
    """A grayscale mask as an alpha channel (white = fully covered)."""
    g = gray.convertToFormat(QImage.Format_Grayscale8)
    return QImage(bytes(g.constBits()), g.width(), g.height(), g.bytesPerLine(), QImage.Format_Alpha8).copy()


def masks_dir() -> Path:
    return data_dir() / "ai-images-masks"


class _Canvas(QWidget):
    changed = Signal()

    def __init__(self, picture: QImage, mask: QImage, parent=None):
        super().__init__(parent)
        self.picture = picture
        self.mask = mask                         # Format_Grayscale8, picture size
        self.brush = 48                          # in picture pixels
        self.erase = False
        self._last: QPointF | None = None
        self._hover: QPointF | None = None
        self.setMouseTracking(True)
        self.setMinimumSize(320, 240)
        self.setCursor(Qt.CrossCursor)
        self._overlay = None
        self._rebuild_overlay()

    # ---- geometry: the picture is shown scaled to fit, centered
    def _rect(self) -> QRectF:
        pw, ph = self.picture.width(), self.picture.height()
        f = min(self.width() / pw, self.height() / ph)
        w, h = pw * f, ph * f
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def _to_pic(self, p: QPointF) -> QPointF:
        r = self._rect()
        return QPointF((p.x() - r.x()) * self.picture.width() / r.width(),
                       (p.y() - r.y()) * self.picture.height() / r.height())

    def _rebuild_overlay(self) -> None:
        ov = QImage(self.mask.size(), QImage.Format_ARGB32_Premultiplied)
        ov.fill(OVERLAY)
        alpha = alpha_of(self.mask)
        p = QPainter(ov)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawImage(0, 0, alpha)
        p.end()
        self._overlay = ov

    def stroke(self, a: QPointF, b: QPointF) -> None:
        p = QPainter(self.mask)
        p.setRenderHint(QPainter.Antialiasing)
        col = QColor(0, 0, 0) if self.erase else QColor(255, 255, 255)
        p.setPen(QPen(col, self.brush, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        if a == b:
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawEllipse(a, self.brush / 2, self.brush / 2)
        else:
            path = QPainterPath(a)
            path.lineTo(b)
            p.drawPath(path)
        p.end()
        self._rebuild_overlay()
        self.update()
        self.changed.emit()

    def clear(self) -> None:
        self.mask.fill(0)
        self._rebuild_overlay()
        self.update()
        self.changed.emit()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = self._rect()
        p.drawImage(r, self.picture)
        if self._overlay is not None:
            p.drawImage(r, self._overlay)
        if self._hover is not None:
            rad = self.brush / 2 * r.width() / self.picture.width()
            p.setPen(QPen(QColor(255, 255, 255, 200), 1))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(self._hover, rad, rad)
        p.end()

    def mousePressEvent(self, e) -> None:
        if e.button() in (Qt.LeftButton, Qt.RightButton):
            erase = self.erase
            if e.button() == Qt.RightButton:          # right button always erases
                self.erase = True
            q = self._to_pic(e.position())
            self._last = q
            self._right = e.button() == Qt.RightButton
            self.stroke(q, q)
            if e.button() == Qt.RightButton:
                self.erase = erase

    def mouseMoveEvent(self, e) -> None:
        self._hover = e.position()
        if self._last is not None:
            q = self._to_pic(e.position())
            erase = self.erase
            if getattr(self, "_right", False):
                self.erase = True
            self.stroke(self._last, q)
            self.erase = erase
            self._last = q
        else:
            self.update()

    def mouseReleaseEvent(self, _e) -> None:
        self._last = None

    def leaveEvent(self, _e) -> None:
        self._hover = None
        self.update()


class MaskPainter(QDialog):
    """Returns (via saved_path) the PNG mask for ``picture_path``; ``mask_path`` = edit an earlier one."""

    def __init__(self, picture_path: str, mask_path: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Paint the area to change")
        self.picture_path = picture_path
        self.saved_path = ""
        pic = QImage(picture_path)
        self.ok = not pic.isNull()
        if not self.ok:
            pic = QImage(512, 512, QImage.Format_RGB32)
            pic.fill(QColor(30, 30, 30))
        mask = QImage(mask_path) if mask_path else QImage()
        if mask.isNull() or mask.size() != pic.size():
            mask = QImage(pic.size(), QImage.Format_Grayscale8)
            mask.fill(0)
        else:
            mask = mask.convertToFormat(QImage.Format_Grayscale8)
        lay = QVBoxLayout(self)
        lay.addWidget(help_label("Paint over the part you want made again - the rest of the picture stays exactly "
                                 "as it is. Left button paints, right button (or Eraser) removes paint."))
        self.canvas = _Canvas(pic, mask)
        lay.addWidget(self.canvas, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel("Brush size"))
        self.size = QSlider(Qt.Horizontal)
        self.size.setRange(4, max(64, min(600, max(pic.width(), pic.height()) // 3)))
        self.size.setValue(min(self.size.maximum(), max(16, max(pic.width(), pic.height()) // 20)))
        self.size.setMinimumWidth(200)
        self.size.setMaximumWidth(320)
        self.size_val = QLabel()
        self.btn_erase = QPushButton("Eraser")
        self.btn_erase.setCheckable(True)
        self.btn_erase.setToolTip("When on, the brush removes paint instead (the right mouse button always does).")
        self.btn_clear = QPushButton("Clear")
        self.btn_clear.setToolTip("Remove all paint.")
        row.addWidget(self.size)
        row.addWidget(self.size_val)
        row.addSpacing(12)
        row.addWidget(self.btn_erase)
        row.addWidget(self.btn_clear)
        row.addStretch(1)
        lay.addLayout(row)
        bb = QDialogButtonBox()
        self.btn_ok = bb.addButton("Use this area", QDialogButtonBox.AcceptRole)
        bb.addButton(QDialogButtonBox.Cancel)
        bb.accepted.connect(self.save_and_close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.size.valueChanged.connect(self._size)
        self.btn_erase.toggled.connect(lambda on: setattr(self.canvas, "erase", on))
        self.btn_clear.clicked.connect(self.canvas.clear)
        self._size(self.size.value())
        self.resize(980, 760)

    def _size(self, v: int) -> None:
        self.canvas.brush = v
        self.size_val.setText(f"{v} px")

    def save(self) -> str:
        d = masks_dir()
        d.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha1(f"{self.picture_path}|{time.time()}".encode()).hexdigest()[:12]
        p = d / f"mask_{h}.png"
        self.canvas.mask.save(str(p), "PNG")
        self.saved_path = str(p)
        return self.saved_path

    def save_and_close(self) -> None:
        self.save()
        self.accept()


def mask_preview(picture_path: str, mask_path: str, size: int = 150) -> QPixmap:
    """A small picture with the painted area tinted, for the Start from card."""
    pic = QImage(picture_path)
    if pic.isNull():
        return QPixmap()
    pic = pic.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation).convertToFormat(
        QImage.Format_ARGB32_Premultiplied)
    m = QImage(mask_path) if mask_path else QImage()
    if not m.isNull():
        m = m.convertToFormat(QImage.Format_Grayscale8).scaled(pic.size(), Qt.IgnoreAspectRatio,
                                                                Qt.SmoothTransformation)
        ov = QImage(pic.size(), QImage.Format_ARGB32_Premultiplied)
        ov.fill(OVERLAY)
        p = QPainter(ov)
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawImage(0, 0, alpha_of(m))
        p.end()
        p = QPainter(pic)
        p.drawImage(0, 0, ov)
        p.end()
    return QPixmap.fromImage(pic)
