"""Converter → Images: pictures from any of PNG, JPG, WebP, AVIF, HEIC, BMP, TIFF, ICO and GIF to any
other, one by one or whole folders. Nothing is changed you didn't ask for."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QColorDialog, QComboBox, QFileDialog, QGridLayout,
                               QHBoxLayout, QHeaderView, QLineEdit, QProgressBar, QPushButton, QRadioButton,
                               QSlider, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
                               QButtonGroup)

from swale.core import imageconv as IC
from swale.ui.cards import FlowLayout, Card, CardArea, help_label
from swale.ui.widgets import FolderPicker, open_folder, primary

RESIZE_Q = [("Keep the size", "none"), ("Longest side", "longest"), ("Percent", "percent"), ("Width", "width"),
            ("Height", "height"), ("Exact size", "exact")]
IN_FILTER = ("Pictures (" + " ".join("*" + e for e in sorted(IC.IN_EXT)) + ");;All files (*)")
HINTS = {"png": "Lossless, keeps transparency.", "jpg": "Photos. No transparency - see Background.",
         "webp": "Small, keeps transparency. Lossy or lossless.",
         "avif": "Very small for photos, keeps transparency. Newer apps only.",
         "heic": "What iPhones save. Small, but not every app opens it.",
         "bmp": "Uncompressed, no transparency.", "tiff": "Lossless (LZW), for print and editing.",
         "ico": "A Windows icon with every size ticked below in one file.",
         "gif": "A still GIF (256 colours). For moving GIFs use the GIF section.",
         "iconset": "One PNG per size in hicolor/<size>x<size>/apps/ - copy the hicolor folder to "
                    "~/.local/share/icons."}


def _collect(paths, recursive: bool) -> list[str]:
    out: list[str] = []
    for p in map(Path, paths):
        if p.is_dir():
            it = p.rglob("*") if recursive else p.iterdir()
            out += [str(x) for x in sorted(it) if x.is_file() and x.suffix.lower() in IC.IN_EXT]
        elif p.is_file():
            out.append(str(p))
    return out


class _DropTree(QTreeWidget):
    def __init__(self, on_paths, parent=None):
        super().__init__(parent)
        self._on_paths = on_paths
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else e.ignore()

    def dragMoveEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else e.ignore()

    def dropEvent(self, e):
        self._on_paths([u.toLocalFile() for u in e.mimeData().urls()])
        e.acceptProposedAction()


class ImageSection(QWidget):
    def __init__(self, settings, status, raw, parent=None):
        super().__init__(parent)
        self.s = settings
        self.status = status
        self.raw = raw
        self.conv = IC.ImageConverter(self)
        self.caps = IC.capabilities()
        self._rows: list[QTreeWidgetItem] = []
        self._running_rows: list[QTreeWidgetItem] = []
        self._ok = 0
        self._last_out = ""
        self._build()
        self._wire()
        self._apply()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.area = CardArea("converter-images", self.s)
        lay.addWidget(self.area, 1)

        # ---- format
        f = Card("img-format", "Change to")
        self.format_card = f
        self.fmt = QComboBox()
        for key in IC.FORMATS:
            ok, why = self.caps.get(key, (False, ""))
            self.fmt.addItem(IC.LABELS[key], key)
            if not ok:
                i = self.fmt.count() - 1
                self.fmt.model().item(i).setEnabled(False)
                self.fmt.setItemData(i, why, Qt.ToolTipRole)
        want = self.s.get("picconv_format", "png")
        i = self.fmt.findData(want)
        self.fmt.setCurrentIndex(i if i >= 0 and self.caps.get(want, (False,))[0] else 0)
        self.fmt_field = f.field("Format", self.fmt, help_label(""), max_width=360)
        self.fmt_hint = self.fmt_field.help
        qrow = QHBoxLayout()
        self.quality = QSlider(Qt.Horizontal)
        self.quality.setRange(1, 100)
        self.quality.setValue(int(self.s.get("picconv_quality", 90)))
        self.quality_box = QSpinBox()
        self.quality_box.setRange(1, 100)
        self.quality_box.setValue(self.quality.value())
        qrow.addWidget(self.quality, 1)
        qrow.addWidget(self.quality_box)
        self.quality_field = f.field("Quality", qrow, "Higher = better picture, bigger file. 80-90 suits most "
                                     "photos.", max_width=420)
        self.lossless = QCheckBox("Lossless (exact pixels, bigger file)")
        self.lossless.setChecked(bool(self.s.get("picconv_lossless", False)))
        f.add(self.lossless)
        brow = QHBoxLayout()
        self.bg = QLineEdit(self.s.get("picconv_background", "#ffffff"))
        self.bg.setMaximumWidth(110)
        self.btn_bg = QPushButton("Pick…")
        brow.addWidget(self.bg)
        brow.addWidget(self.btn_bg)
        brow.addStretch(1)
        self.bg_field = f.field("Background", brow, "Fills transparent parts - this format has no "
                                "transparency.", max_width=420)
        self.strip = QCheckBox("Strip metadata (camera details, location, colour profile)")
        self.strip.setChecked(bool(self.s.get("picconv_strip", False)))
        self.strip.setToolTip("Off: everything the picture carries is kept, as far as the new format allows.")
        f.add(self.strip)
        orow = QVBoxLayout()
        self.same = QCheckBox("Save next to the original")
        self.same.setChecked(bool(self.s.get("picconv_same_dir", True)))
        self.out = FolderPicker(self.s.get("picconv_out_dir") or "")
        orow.addWidget(self.same)
        orow.addWidget(self.out)
        f.field("Save to", orow, max_width=None)
        self.area.add_card(f, 0, 10)

        # ---- resize
        r = Card("img-resize", "Size")
        self.resize_card = r
        self.resize_mode = QComboBox()
        for label, key in RESIZE_Q:
            self.resize_mode.addItem(label, key)
        self.resize_mode.setCurrentIndex(max(0, self.resize_mode.findData(self.s.get("picconv_resize", "none"))))
        r.field("Resize", self.resize_mode, max_width=320)
        self.size_val = QSpinBox()
        self.size_val.setRange(1, 20000)
        self.size_val.setValue(int(self.s.get("picconv_size", 1920)))
        self.size_field = r.field("Size", self.size_val, max_width=220)
        erow = QHBoxLayout()
        self.ex_w = QSpinBox()
        self.ex_h = QSpinBox()
        for sb, key, d in ((self.ex_w, "picconv_w", 1920), (self.ex_h, "picconv_h", 1080)):
            sb.setRange(1, 20000)
            sb.setSuffix(" px")
            sb.setValue(int(self.s.get(key, d)))
        erow.addWidget(self.ex_w)
        erow.addWidget(self.ex_h)
        erow.addStretch(1)
        self.exact_field = r.field("Width × height", erow, max_width=320)
        self.keep_aspect = QCheckBox("Keep the shape (fit inside)")
        self.keep_aspect.setChecked(bool(self.s.get("picconv_keep_aspect", True)))
        r.add(self.keep_aspect)
        self.area.add_card(r, 0, 20)

        # ---- icons
        ic = Card("img-icons", "Icon sizes")
        self.icon_card = ic
        grid = QGridLayout()
        self.ico_boxes: dict[int, QCheckBox] = {}
        saved = self.s.get("picconv_ico_sizes") or list(IC.ICO_SIZES)
        for n, size in enumerate(IC.ICO_SIZES):
            cb = QCheckBox(f"{size} px")
            cb.setChecked(size in saved)
            self.ico_boxes[size] = cb
            grid.addWidget(cb, n // 4, n % 4)
        self.ico_field = ic.field("Sizes in the .ico", grid, max_width=420)
        self.iconset_hint = help_label("Sizes: " + ", ".join(str(s) for s in IC.HICOLOR_SIZES) + " px.")
        ic.add(self.iconset_hint)
        sq = QHBoxLayout()
        g = QButtonGroup(self)
        self.sq_pad = QRadioButton("Pad (keep everything)")
        self.sq_crop = QRadioButton("Crop the middle")
        for b in (self.sq_pad, self.sq_crop):
            g.addButton(b)
            sq.addWidget(b)
        sq.addStretch(1)
        (self.sq_crop if self.s.get("picconv_square") == "crop" else self.sq_pad).setChecked(True)
        ic.field("Make square", sq, "Icons are square; pictures that aren't get transparent edges or are cut.",
                 max_width=None)
        self.sharpen = QCheckBox("Sharpen the small sizes (48 px and below)")
        self.sharpen.setChecked(bool(self.s.get("picconv_sharpen", True)))
        ic.add(self.sharpen)
        self.icon_name = QLineEdit(self.s.get("picconv_icon_name", ""))
        self.icon_name.setPlaceholderText("The picture's name")
        self.name_field = ic.field("Icon name", self.icon_name, "The file name your .desktop file's Icon= uses.",
                                   max_width=360)
        self.area.add_card(ic, 0, 30)

        # ---- files
        fc = Card("img-files", "Pictures", grow=True)
        self.files_card = fc
        self.tree = _DropTree(self.add_paths)
        self.tree.setColumnCount(2)
        self.tree.setHeaderLabels(["Picture", "Result"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setMinimumHeight(160)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().resizeSection(1, 260)
        fc.add(help_label("Drag & drop pictures or folders here"))
        fc.add(self.tree, 1)
        self.recursive = QCheckBox("Include subfolders when adding a folder")
        self.recursive.setChecked(bool(self.s.get("picconv_recursive", True)))
        fc.add(self.recursive)
        brow = FlowLayout()
        self.btn_add = QPushButton("Add pictures…")
        self.btn_add_dir = QPushButton("Add folder…")
        self.btn_remove = QPushButton("Remove")
        self.btn_clear = QPushButton("Clear")
        self.btn_open = QPushButton("Open folder")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_start = primary("Convert")
        for b in (self.btn_add, self.btn_add_dir, self.btn_remove, self.btn_clear):
            brow.addWidget(b)
        brow.addStretch(1)
        for b in (self.btn_open, self.btn_cancel, self.btn_start):
            brow.addWidget(b)
        fc.add_layout(brow)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        fc.add(self.progress)
        self.area.add_card(fc, 1, 40)

    def _wire(self) -> None:
        self.fmt.currentIndexChanged.connect(lambda _i: self._apply())
        self.resize_mode.currentIndexChanged.connect(lambda _i: self._apply())
        self.lossless.toggled.connect(lambda _on: self._apply())
        self.quality.valueChanged.connect(self.quality_box.setValue)
        self.quality_box.valueChanged.connect(self.quality.setValue)
        self.btn_bg.clicked.connect(self._pick_bg)
        self.same.toggled.connect(lambda on: self.out.setEnabled(not on))
        self.out.setEnabled(not self.same.isChecked())
        self.btn_add.clicked.connect(self._pick_files)
        self.btn_add_dir.clicked.connect(self._pick_dir)
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear.clicked.connect(self.clear_rows)
        self.btn_start.clicked.connect(self.start)
        self.btn_cancel.clicked.connect(self.conv.cancel)
        self.btn_open.clicked.connect(self._open)
        self.conv.job_started.connect(self._started)
        self.conv.job_done.connect(self._done)
        self.conv.job_failed.connect(self._failed)
        self.conv.finished.connect(self._finished)

    def format(self) -> str:
        return self.fmt.currentData() or "png"

    def _apply(self) -> None:
        fmt = self.format()
        self.fmt_hint.setText(HINTS.get(fmt, ""))
        lossy_capable = fmt in IC.LOSSY
        self.lossless.setVisible(fmt in ("webp", "avif", "heic"))
        self.quality_field.setVisible(lossy_capable and not (self.lossless.isVisible() and self.lossless.isChecked()))
        self.bg_field.setVisible(fmt in IC.NO_ALPHA)
        icons = fmt in ("ico", "iconset")
        self.icon_card.setVisible(icons)
        self.resize_card.setVisible(not icons)
        self.ico_field.setVisible(fmt == "ico")
        self.iconset_hint.setVisible(fmt == "iconset")
        self.name_field.setVisible(fmt == "iconset")
        mode = self.resize_mode.currentData()
        self.size_field.setVisible(mode in ("longest", "percent", "width", "height"))
        self.size_val.setSuffix(" %" if mode == "percent" else " px")
        self.exact_field.setVisible(mode == "exact")
        self.keep_aspect.setVisible(mode == "exact")
        self.btn_start.setText("Make icons" if icons else f"Convert to {IC.LABELS[fmt].split(' ')[0]}")

    def _pick_bg(self) -> None:
        c = QColorDialog.getColor(QColor(self.bg.text() or "#ffffff"), self, "Background")
        if c.isValid():
            self.bg.setText(c.name())

    # ------------------------------------------------------------------ files
    def rows(self) -> list[QTreeWidgetItem]:
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def add_paths(self, paths) -> int:
        files = _collect(paths, self.recursive.isChecked())
        have = {r.data(0, Qt.UserRole) for r in self.rows()}
        n = 0
        for p in files:
            if p in have:
                continue
            it = QTreeWidgetItem([Path(p).name, ""])
            it.setData(0, Qt.UserRole, p)
            it.setToolTip(0, p)
            self.tree.addTopLevelItem(it)
            have.add(p)
            n += 1
        if paths and not files:
            self.status.showMessage("No pictures found there.", 4000)
        return n

    def _pick_files(self) -> None:
        ps, _ = QFileDialog.getOpenFileNames(self, "Add pictures", str(Path.home()), IN_FILTER)
        self.add_paths(ps)

    def _pick_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Add a folder of pictures", str(Path.home()))
        if d:
            self.add_paths([d])

    def remove_selected(self) -> None:
        if self.conv.running:
            return
        for it in self.tree.selectedItems():
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(it))

    def clear_rows(self) -> None:
        if not self.conv.running:
            self.tree.clear()

    # ------------------------------------------------------------------ run
    def job_for(self, src: str) -> IC.ImageJob:
        fmt = self.format()
        return IC.ImageJob(
            src=src, fmt=fmt, out_dir="" if self.same.isChecked() else self.out.path(),
            quality=self.quality.value(), lossless=self.lossless.isChecked() and fmt in ("webp", "avif", "heic"),
            resize=self.resize_mode.currentData() or "none", size=self.size_val.value(),
            width=self.ex_w.value(), height=self.ex_h.value(), keep_aspect=self.keep_aspect.isChecked(),
            strip=self.strip.isChecked(), background=self.bg.text().strip() or "#ffffff",
            ico_sizes=[s for s, cb in self.ico_boxes.items() if cb.isChecked()],
            square="crop" if self.sq_crop.isChecked() else "pad", sharpen=self.sharpen.isChecked(),
            icon_name=self.icon_name.text().strip())

    def start(self) -> int:
        if self.conv.running:
            return 0
        rows = self.rows()
        if not rows:
            self.status.showMessage("Add some pictures first.", 4000)
            return 0
        if self.format() == "ico" and not any(cb.isChecked() for cb in self.ico_boxes.values()):
            self.status.showMessage("Tick at least one icon size.", 4000)
            return 0
        self.store_settings()
        self._running_rows = rows
        self._ok = 0
        for r in rows:
            r.setText(1, "Waiting")
        self.progress.setRange(0, len(rows))
        self.progress.setValue(0)
        self.btn_start.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.conv.start([self.job_for(r.data(0, Qt.UserRole)) for r in rows])
        return len(rows)

    def _started(self, i: int, _src: str) -> None:
        if i < len(self._running_rows):
            self._running_rows[i].setText(1, "Converting…")

    def _done(self, i: int, out: str, note: str) -> None:
        self._ok += 1
        self._last_out = out
        if i < len(self._running_rows):
            r = self._running_rows[i]
            r.setText(1, Path(out).name + (f"  ({note})" if note else ""))
            r.setToolTip(1, out)
            r.setData(1, Qt.UserRole, out)
        self.progress.setValue(self.progress.value() + 1)
        self.raw.append(f"{self._running_rows[i].data(0, Qt.UserRole) if i < len(self._running_rows) else ''}"
                        f" -> {out}" + (f" ({note})" if note else ""))

    def _failed(self, i: int, msg: str) -> None:
        if i < len(self._running_rows):
            self._running_rows[i].setText(1, f"Failed: {msg}")
            self._running_rows[i].setToolTip(1, msg)
        self.progress.setValue(self.progress.value() + 1)
        self.raw.append(f"Picture failed: {msg}")

    def _finished(self) -> None:
        self.btn_start.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        n = len(self._running_rows)
        self.status.showMessage(f"Pictures: {self._ok} of {n} converted.", 8000)

    def _open(self) -> None:
        if self._last_out:
            p = Path(self._last_out)
            open_folder(str(p if p.is_dir() else p.parent))
        elif not self.same.isChecked() and self.out.path():
            open_folder(self.out.path())

    def store_settings(self) -> None:
        s = self.s
        s.set("picconv_format", self.format())
        s.set("picconv_quality", self.quality.value())
        s.set("picconv_lossless", self.lossless.isChecked())
        s.set("picconv_background", self.bg.text().strip() or "#ffffff")
        s.set("picconv_strip", self.strip.isChecked())
        s.set("picconv_same_dir", self.same.isChecked())
        s.set("picconv_out_dir", self.out.path())
        s.set("picconv_resize", self.resize_mode.currentData())
        s.set("picconv_size", self.size_val.value())
        s.set("picconv_w", self.ex_w.value())
        s.set("picconv_h", self.ex_h.value())
        s.set("picconv_keep_aspect", self.keep_aspect.isChecked())
        s.set("picconv_ico_sizes", [k for k, cb in self.ico_boxes.items() if cb.isChecked()])
        s.set("picconv_square", "crop" if self.sq_crop.isChecked() else "pad")
        s.set("picconv_sharpen", self.sharpen.isChecked())
        s.set("picconv_icon_name", self.icon_name.text().strip())
        s.set("picconv_recursive", self.recursive.isChecked())

    def shutdown(self) -> None:
        self.conv.cancel()
        try:
            self.store_settings()
        except RuntimeError:
            pass
