"""Swale's own picture viewer for AI Images results: zoom, previous / next, the picture's prompt,
seed and settings, "Open in other app" and "Reuse settings"."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
                               QVBoxLayout, QWidget)

from swale.ui.widgets import open_folder

from . import meta, workflows as wf

ZOOMS = [0.1, 0.15, 0.25, 0.33, 0.5, 0.67, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0]


def settings_of(entry: dict) -> dict | None:
    """A result's settings: from the Results list, else from inside the picture file."""
    st = entry.get("settings")
    if isinstance(st, dict) and st.get("per_type"):
        return st
    m = meta.read(entry.get("path", ""))
    return (m or {}).get("settings") if m else None


def image_size(path: str) -> tuple[int, int] | None:
    """The picture's real pixel size, read from the file header (no decoding)."""
    try:
        from PySide6.QtGui import QImageReader
        sz = QImageReader(str(path)).size()
        if sz.isValid() and sz.width() > 0:
            return sz.width(), sz.height()
    except Exception:  # noqa: BLE001
        pass
    try:
        import struct
        with open(path, "rb") as f:
            head = f.read(32)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", head[16:24])
    except OSError:
        pass
    return None


def describe(entry: dict) -> str:
    """The plain-language summary shown next to the picture."""
    path = entry.get("path", "")
    st = settings_of(entry)
    lines = [Path(path).name]
    real = image_size(path) if path else None
    if real:
        lines.append(f"Picture: {real[0]} × {real[1]} pixels")
    if entry.get("kind") == "base":
        lines.append("(the picture before the hires pass)")
    if not st:
        lines.append("\nNo Swale settings stored for this picture.")
        return "\n".join(lines)
    st = wf.normalize(st)
    t = st["type"]
    p = st["per_type"][t]
    seed = entry.get("seed", st.get("seed"))
    lines += ["", f"Seed: {seed}", f"Model type: {wf.TYPE_LABELS.get(t, t)}",
              f"Model: {wf.strip_prefix(p.get('model', '')) or '-'}"]
    if t == "diffusion":
        lines.append(f"Text encoder: {p.get('clip') or '-'}" + (f" + {p['clip2']}" if p.get("clip2") else ""))
    loras = [f"{l['name']} ({l['strength']:g})" for l in p.get("loras") or [] if l.get("on") and l.get("name")]
    if loras:
        lines.append("LoRAs: " + ", ".join(loras))
    lines += [f"Size setting: {p['width']} × {p['height']}"
              + (" (the picture differs: started from a picture or made bigger)"
                 if real and tuple(real) != (int(p['width']), int(p['height'])) else ""),
              f"Steps: {p['steps']} · CFG {p['cfg']:g}",
              f"Sampler: {p['sampler']} / {p['scheduler']}"]
    if t == "diffusion" and (p.get("clip_type") == "flux" or p.get("clip2")):
        lines.append(f"Flux guidance: {p.get('guidance', 3.5):g}")
    mode = st.get("mode", "txt2img")
    if mode == "img2img":
        lines.append(f"Started from: {Path(st.get('init_image', '')).name} (change strength {st.get('i2i_denoise'):g})")
    elif mode == "inpaint":
        lines.append(f"Inpainted: {Path(st.get('init_image', '')).name} (strength {st.get('inpaint_denoise'):g})")
    if st.get("hires_on"):
        up = st.get("hires_upscaler") or "plain resize"
        lines.append(f"Hires pass: ×{float(st.get('hires_scale', 1.5)):g}, strength {float(st.get('hires_denoise', 0.35)):g}, "
                     f"{p.get('hires_steps')} steps, {up}")
    lines += ["", "Prompt:", st.get("prompt", "") or "-"]
    if (p.get("negative") or "").strip():
        lines += ["", "Negative prompt:", p["negative"]]
    return "\n".join(lines)


class ImageViewer(QDialog):
    """Shows ``entries`` (Results list entries, newest first) starting at ``index``."""
    reuse = Signal(dict)
    use_as_start = Signal(dict)

    def __init__(self, entries: list[dict], index: int = 0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("AI Images - viewer")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.entries = entries
        self.i = max(0, min(index, len(entries) - 1))
        self.zoom = 0.0                     # 0 = fit to window
        self._pm = QPixmap()
        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Horizontal)
        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignCenter)
        self.scroll.setWidgetResizable(False)
        self.scroll.setStyleSheet("QScrollArea { background: #101215; border: none; }")
        self.pic = QLabel()
        self.pic.setAlignment(Qt.AlignCenter)
        self.scroll.setWidget(self.pic)
        self.scroll.viewport().installEventFilter(self)
        split.addWidget(self.scroll)
        side = QWidget()
        sl = QVBoxLayout(side)
        sl.setContentsMargins(8, 0, 0, 0)
        self.info = QPlainTextEdit()
        self.info.setReadOnly(True)
        sl.addWidget(self.info, 1)
        for label, fn, tip in (
                ("Reuse settings", lambda: self.reuse.emit(self.entry), "Put this picture's prompt, seed and "
                                                                       "settings back into the form."),
                ("Use as starting picture", lambda: self.use_as_start.emit(self.entry),
                 "Image to image: make a new picture that starts from this one."),
                ("Open in other app", self.open_other, "Open it in your computer's usual picture program."),
                ("Open its folder", lambda: open_folder(str(Path(self.entry["path"]).parent)), "")):
            b = QPushButton(label)
            if tip:
                b.setToolTip(tip)
            b.clicked.connect(fn)
            sl.addWidget(b)
        split.addWidget(side)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([900, 300])
        lay.addWidget(split, 1)
        row = QHBoxLayout()
        self.btn_prev = QPushButton("◀  Previous")
        self.btn_next = QPushButton("Next  ▶")
        self.btn_fit = QPushButton("Fit")
        self.btn_out = QPushButton("−")
        self.btn_in = QPushButton("+")
        self.btn_100 = QPushButton("100%")
        self.zoom_label = QLabel()
        self.pos_label = QLabel()
        for b in (self.btn_out, self.btn_in):
            b.setFixedWidth(40)
        row.addWidget(self.btn_prev)
        row.addWidget(self.btn_next)
        row.addWidget(self.pos_label)
        row.addStretch(1)
        row.addWidget(QLabel("Zoom"))
        for w in (self.btn_out, self.btn_in, self.btn_fit, self.btn_100, self.zoom_label):
            row.addWidget(w)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addSpacing(12)
        row.addWidget(close)
        lay.addLayout(row)
        self.btn_prev.clicked.connect(lambda: self.go(-1))
        self.btn_next.clicked.connect(lambda: self.go(1))
        self.btn_fit.clicked.connect(lambda: self.set_zoom(0.0))
        self.btn_100.clicked.connect(lambda: self.set_zoom(1.0))
        self.btn_in.clicked.connect(lambda: self.step_zoom(1))
        self.btn_out.clicked.connect(lambda: self.step_zoom(-1))
        for key, fn in (("Left", lambda: self.go(-1)), ("Right", lambda: self.go(1)), ("+", lambda: self.step_zoom(1)),
                        ("=", lambda: self.step_zoom(1)), ("-", lambda: self.step_zoom(-1)),
                        ("0", lambda: self.set_zoom(0.0)), ("1", lambda: self.set_zoom(1.0))):
            QShortcut(QKeySequence(key), self, activated=fn)
        self.resize(1280, 860)
        self.show_index(self.i)

    @property
    def entry(self) -> dict:
        return self.entries[self.i] if self.entries else {}

    def show_index(self, i: int) -> None:
        if not self.entries:
            return
        self.i = max(0, min(i, len(self.entries) - 1))
        self._pm = QPixmap(self.entry.get("path", ""))
        self.info.setPlainText(describe(self.entry))
        self.pos_label.setText(f"{self.i + 1} of {len(self.entries)}")
        self.btn_prev.setEnabled(self.i > 0)
        self.btn_next.setEnabled(self.i < len(self.entries) - 1)
        self._render()

    def go(self, d: int) -> None:
        self.show_index(self.i + d)

    def _fit_factor(self) -> float:
        if self._pm.isNull():
            return 1.0
        vp = self.scroll.viewport().size()
        return max(0.02, min((vp.width() - 4) / self._pm.width(), (vp.height() - 4) / self._pm.height(), 8.0))

    def current_zoom(self) -> float:
        return self.zoom or self._fit_factor()

    def set_zoom(self, z: float) -> None:
        self.zoom = z
        self._render()

    def step_zoom(self, d: int) -> None:
        z = self.current_zoom()
        if d > 0:
            nz = next((x for x in ZOOMS if x > z + 1e-6), ZOOMS[-1])
        else:
            nz = next((x for x in reversed(ZOOMS) if x < z - 1e-6), ZOOMS[0])
        self.set_zoom(nz)

    def _render(self) -> None:
        if self._pm.isNull():
            self.pic.setText("Can't open this picture (was it moved or deleted?)")
            self.pic.adjustSize()
            self.zoom_label.setText("")
            return
        z = self.current_zoom()
        w, h = max(1, int(self._pm.width() * z)), max(1, int(self._pm.height() * z))
        self.pic.setPixmap(self._pm.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.pic.resize(w, h)
        self.zoom_label.setText(("Fit · " if not self.zoom else "") + f"{z * 100:.0f}%")

    def open_other(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.entry.get("path", "")))

    def eventFilter(self, obj, e) -> bool:
        from PySide6.QtCore import QEvent
        if obj is self.scroll.viewport() and e.type() == QEvent.Wheel and e.modifiers() & Qt.ControlModifier:
            self.step_zoom(1 if e.angleDelta().y() > 0 else -1)
            return True
        return super().eventFilter(obj, e)

    def showEvent(self, e) -> None:
        super().showEvent(e)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._render)            # fit to the viewport once it has its real size

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if not self.zoom:
            self._render()
