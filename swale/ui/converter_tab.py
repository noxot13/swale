"""Converter tab: any audio format, shrink video (GPU/CPU), or change container."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton,
                               QRadioButton, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from swale.core.audio import DEFAULT_FORMAT, fill_format_combo, short_label
from swale.core.converter import MEDIA_EXT, Converter, Job, format_codec
from swale.core.tools import best_hw_encoder, encoder_label
from swale.ui.cards import FlowLayout, Card, CardArea, Field, TabHeader, help_label
from swale.ui.widgets import Collapsible, FolderPicker, RawLog, open_folder, primary

SHRINK_Q = [("High quality", "high"), ("Balanced · max 1080p", "balanced"), ("Small · max 720p", "small"),
            ("Phone · 1080p, 30 fps", "phone_hd"), ("Phone · 720p, 30 fps", "phone_small")]
UPSCALE_Q = [("720p", 720), ("1080p (Full HD)", 1080), ("1440p", 1440), ("2160p (4K)", 2160)]
RES_Q = [("Preset size", 0), ("Keep original size", -1), ("2160p", 2160), ("1440p", 1440), ("1080p", 1080),
         ("720p", 720), ("480p", 480), ("360p", 360)]
FPS_Q = [("Preset / original", 0), ("Max 60 fps", 60), ("Max 30 fps", 30), ("Max 24 fps", 24)]
VCODEC_Q = [("H.264 (plays everywhere)", "h264"), ("H.265 / HEVC", "hevc"), ("AV1 (slow to encode)", "av1"),
            ("VP9 (WebM, CPU)", "vp9")]
VFORMAT_Q = [("MP4", "mp4"), ("MKV", "mkv"), ("WebM (VP9 + Opus)", "webm"), ("MOV", "mov")]
VQUALITY_Q = [("High quality", "high"), ("Balanced", "balanced"), ("Smaller file", "small")]
SECTIONS = [("Audio & video", "av"), ("GIF", "gif"), ("Images", "images")]
VFORMAT_HINTS = {"mp4": "Plays everywhere.", "mkv": "Takes any codec, subtitles and cover art.",
                 "webm": "VP9 video + Opus sound (AV1 if you pick it) - for the web. VP9 encodes on the CPU.",
                 "mov": "H.264 / H.265 + AAC - for Apple apps and editors."}
SPEED_Q = [("Fast", "fast"), ("Medium", "medium"), ("Slow", "slow")]
VAUDIO_Q = [("AAC", "aac"), ("Opus", "opus"), ("MP3", "mp3"), ("Keep original audio (copy)", "copy")]
VKBPS_Q = [("320 kbps", 320), ("256 kbps", 256), ("192 kbps", 192), ("160 kbps", 160), ("128 kbps", 128)]
REMUX_Q = [("MP4", "mp4"), ("MKV", "mkv"), ("MOV", "mov"), ("WebM", "webm")]
RATE_Q = [("Keep original", 0), ("48 kHz", 48000), ("44.1 kHz", 44100)]
CHAN_Q = [("Keep original", 0), ("Stereo", 2), ("Mono", 1)]
MODES = [("Convert audio", "audio"), ("Shrink video", "shrink"), ("Upscale video", "upscale"),
         ("Convert video (another format, same size)", "convert"),
         ("Change container (MP4 / MKV / MOV / WebM, fast)", "remux")]


class _DropTree(QTreeWidget):
    def __init__(self, on_files, parent=None):
        super().__init__(parent)
        self._on_files = on_files
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else e.ignore()

    def dragMoveEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else e.ignore()

    def dropEvent(self, e):
        paths = []
        for u in e.mimeData().urls():
            p = Path(u.toLocalFile())
            if p.is_dir():
                paths += [str(x) for x in sorted(p.rglob("*")) if x.suffix.lower() in MEDIA_EXT]
            elif p.is_file():
                paths.append(str(p))
        self._on_files(paths)
        e.acceptProposedAction()


class ConverterTab(QWidget):
    title = "Converter"
    icon = "view-refresh"
    _gpu_ready = Signal(str)

    def __init__(self, settings, status, parent=None):
        super().__init__(parent)
        self.s = settings
        self.status = status
        self.conv = Converter(self)
        self._job_rows: list[QTreeWidgetItem] = []
        self.gpu_name: str | None = None
        self._build()
        self._wire()
        self._apply_mode()
        threading.Thread(target=lambda: self._gpu_ready.emit(best_hw_encoder() or ""), daemon=True).start()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        self.header = TabHeader("Converter", "Audio and video, GIFs and pictures - drop files below, pick what to "
                                "do, press Start.")
        root.addWidget(self.header)

        # ---- section switcher
        srow = QHBoxLayout()
        srow.setSpacing(0)
        self.section_btns: dict[str, QPushButton] = {}
        sg = QButtonGroup(self)
        sg.setExclusive(True)
        for i, (label, key) in enumerate(SECTIONS):
            b = QPushButton(label.replace("&", "&&"))        # "&" would be a keyboard mnemonic
            b.setCheckable(True)
            b.setObjectName("segmentFirst" if i == 0 else "segmentLast" if i == len(SECTIONS) - 1 else "segment")
            b.setCursor(Qt.PointingHandCursor)
            sg.addButton(b)
            self.section_btns[key] = b
            srow.addWidget(b)
        srow.addStretch(1)
        root.addLayout(srow)

        # ================================================= Audio & video
        self.av_page = QWidget()
        avl = QVBoxLayout(self.av_page)
        avl.setContentsMargins(0, 0, 0, 0)
        self.area = CardArea("converter", self.s)
        self.header.add_area(self.area)
        avl.addWidget(self.area, 1)
        root.addWidget(self.av_page, 1)

        c = Card("task", "What to do")
        self.task_card = c
        mcol = QVBoxLayout()
        mcol.setSpacing(4)
        self.mode_btns: dict[str, QRadioButton] = {}
        g = QButtonGroup(self)
        for label, key in MODES:
            rb = QRadioButton(label)
            g.addButton(rb)
            self.mode_btns[key] = rb
            mcol.addWidget(rb)
        self.mode_btns.get(self.s.get("conv_mode", "audio"), self.mode_btns["audio"]).setChecked(True)
        c.field("Task", mcol)

        self.fmt = QComboBox()
        fill_format_combo(self.fmt, self.s.get("conv_format", DEFAULT_FORMAT))
        self.preset = QComboBox()
        for label, key in SHRINK_Q:
            self.preset.addItem(label, key)
        self.preset.setCurrentIndex(max(0, self.preset.findData(self.s.get("conv_shrink_preset", "balanced"))))
        self.upscale = QComboBox()
        for label, key in UPSCALE_Q:
            self.upscale.addItem(label, key)
        self.upscale.setCurrentIndex(max(0, self.upscale.findData(int(self.s.get("conv_upscale_to", 1080)))))
        self.upscale.setToolTip("Target size of the short side (a portrait video counts by its width). "
                                "Uses the Lanczos filter; videos already this big are left at their size.")
        self.vquality = QComboBox()
        for label, key in VQUALITY_Q:
            self.vquality.addItem(label, key)
        self.vquality.setCurrentIndex(max(0, self.vquality.findData(self.s.get("conv_vquality", "balanced"))))
        self.vformat = QComboBox()
        for label, key in VFORMAT_Q:
            self.vformat.addItem(label, key)
        self.vformat.setCurrentIndex(max(0, self.vformat.findData(self.s.get("conv_vformat", "mp4"))))
        self.remux = QComboBox()
        for label, key in REMUX_Q:
            self.remux.addItem(label, key)
        self.remux.setCurrentIndex(max(0, self.remux.findData(self.s.get("conv_remux_to", "mp4"))))
        self.encoder = QComboBox()
        self.encoder.addItem("Auto (GPU if available)", "auto")
        self.encoder.addItem("GPU (detecting…)", "gpu")
        self.encoder.addItem("CPU (libx264)", "cpu")
        self.encoder.setCurrentIndex(max(0, self.encoder.findData(self.s.get("conv_encoder", "auto"))))
        self.fmt_field = c.field("Format", self.fmt, max_width=360)
        self.preset_field = c.field("Size", self.preset, max_width=360)
        self.upscale_field = c.field("Upscale to", self.upscale, max_width=360)
        self.vquality_field = c.field("Quality", self.vquality, "Higher quality = bigger file. Fine-tune under "
                                      "Advanced video options.", max_width=360)
        self.vformat_field = c.field("Video format", self.vformat, help_label(""), max_width=360)
        self.vformat_hint = self.vformat_field.help
        self.enc_field = c.field("Encoder", self.encoder, max_width=360)
        self.remux_field = c.field("Change to", self.remux, "From whatever the file is now: MP4, MKV, MOV or "
                                   "WebM.", max_width=360)
        # old names (labels of the form rows), kept for add-ons / tests
        self.fmt_row_lbl, self.preset_lbl, self.upscale_lbl = (self.fmt_field.label, self.preset_field.label,
                                                               self.upscale_field.label)
        self.enc_lbl, self.remux_lbl = self.enc_field.label, self.remux_field.label
        self.mode_hint = help_label("")
        c.add(self.mode_hint)

        orow = QVBoxLayout()
        self.same = QCheckBox("Save next to the original")
        self.same.setChecked(bool(self.s.get("conv_same_dir", False)))
        self.out = FolderPicker(self.s.get("conv_out_dir"))
        orow.addWidget(self.same)
        orow.addWidget(self.out)
        c.field("Save to", orow, max_width=None)

        adv = QWidget()
        af = QVBoxLayout(adv)
        af.setContentsMargins(0, 0, 0, 0)
        self.rate = QComboBox()
        for label, v in RATE_Q:
            self.rate.addItem(label, v)
        self.rate.setCurrentIndex(max(0, self.rate.findData(int(self.s.get("conv_rate", 48000)))))
        self.channels = QComboBox()
        for label, v in CHAN_Q:
            self.channels.addItem(label, v)
        self.channels.setCurrentIndex(max(0, self.channels.findData(int(self.s.get("conv_channels", 2)))))
        af.addWidget(Field("Sample rate", self.rate, max_width=300))
        af.addWidget(Field("Channels", self.channels, max_width=300))
        self.adv = Collapsible("Advanced", adv, False)
        c.add(self.adv)

        # Advanced video options (shrink / upscale / convert)
        vadv = QWidget()
        vf = QVBoxLayout(vadv)
        vf.setContentsMargins(0, 0, 0, 0)

        def combo(items, key, default):
            cb = QComboBox()
            for label, v in items:
                cb.addItem(label, v)
            cb.setCurrentIndex(max(0, cb.findData(self.s.get(key, default))))
            return cb
        self.v_crf = QSpinBox()
        self.v_crf.setRange(0, 51)
        self.v_crf.setSpecialValueText("Preset")
        self.v_crf.setValue(int(self.s.get("conv_crf", 0) or 0))
        self.v_crf.setToolTip("CRF (CPU) / CQ (graphics card): lower = better quality and bigger files. "
                              "18-23 looks great, 24-28 is a good balance, 30+ is small.")
        self.v_res = combo(RES_Q, "conv_res", 0)
        self.v_res.setToolTip("Size limit on the short side, so phone (portrait) videos are treated right.")
        self.v_fps = combo(FPS_Q, "conv_fps", 0)
        self.v_codec = combo(VCODEC_Q, "conv_vcodec", "h264")
        self.v_speed = combo(SPEED_Q, "conv_speed", "medium")
        self.v_acodec = combo(VAUDIO_Q, "conv_acodec", "aac")
        self.v_acodec.setToolTip("Keep original audio copies the sound as-is (no quality loss). If it doesn't "
                                 "fit the video format, Swale uses AAC (Opus for WebM) at 320 kbps instead.")
        self.v_akbps = combo(VKBPS_Q, "conv_akbps", 320)
        for label, w, hint in (("Quality (CRF / CQ)", self.v_crf, "Lower = better quality and bigger files."),
                               ("Resolution", self.v_res, None), ("Frame rate", self.v_fps, None),
                               ("Video codec", self.v_codec, "WebM uses VP9 or AV1, MOV uses H.264 or H.265 - "
                                                             "Swale switches when needed."),
                               ("Encoder speed", self.v_speed, None), ("Audio", self.v_acodec, None),
                               ("Audio bitrate", self.v_akbps, None)):
            vf.addWidget(Field(label, w, hint, max_width=320))
        self.vadv = Collapsible("Advanced video options", vadv, bool(self.s.get("conv_video_adv_open", False)))
        c.add(self.vadv)
        self.area.add_card(c, 0, 10)

        fc = Card("files", "Files", grow=True)
        self.files_card = fc
        self.tree = _DropTree(self.add_files)
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["File", "Progress", "Result"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setMinimumHeight(150)
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Fixed)
        h.resizeSection(1, 150)
        h.resizeSection(2, 220)
        fc.add(help_label("Drag & drop files or folders here"))
        fc.add(self.tree, 1)
        # remux misfits: explain, offer a full convert
        self.misfit_box = QFrame()
        self.misfit_box.setObjectName("banner")
        mb = QVBoxLayout(self.misfit_box)
        self.misfit_text = QLabel("")
        self.misfit_text.setWordWrap(True)
        mrow = QHBoxLayout()
        self.btn_full = QPushButton("Convert them fully instead")
        self.btn_full.setToolTip("Re-encodes only what doesn't fit (e.g. H.264 → VP9 for WebM). Takes longer.")
        self.btn_misfit_close = QPushButton("Dismiss")
        mrow.addWidget(self.btn_full)
        mrow.addStretch(1)
        mrow.addWidget(self.btn_misfit_close)
        mb.addWidget(self.misfit_text)
        mb.addLayout(mrow)
        self.misfit_box.hide()
        fc.add(self.misfit_box)
        brow = FlowLayout()
        self.btn_add = QPushButton("Add files…")
        self.btn_remove = QPushButton("Remove")
        self.btn_clear = QPushButton("Clear")
        self.btn_start = primary("Start")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_open = QPushButton("Open folder")
        for b in (self.btn_add, self.btn_remove, self.btn_clear):
            brow.addWidget(b)
        brow.addStretch(1)
        for b in (self.btn_open, self.btn_cancel, self.btn_start):
            brow.addWidget(b)
        fc.add_layout(brow)
        self.overall = QProgressBar()
        self.overall.setRange(0, 1000)
        fc.add(self.overall)
        self.area.add_card(fc, 1, 20)

        # ================================================= GIF + Images (own modules)
        self.raw = RawLog()
        from swale.ui.gif_section import GifSection
        from swale.ui.image_section import ImageSection
        self.gif = GifSection(self.s, self.status, self.raw)
        self.header.add_area(self.gif.area)
        root.addWidget(self.gif, 1)
        self.images = ImageSection(self.s, self.status, self.raw)
        self.header.add_area(self.images.area)
        root.addWidget(self.images, 1)
        self.sections = {"av": self.av_page, "gif": self.gif, "images": self.images}
        root.addWidget(self.raw)
        self.show_section(self.s.get("conv_section", "av"))

    def show_section(self, key: str) -> None:
        key = key if key in self.sections else "av"
        for k, w in self.sections.items():
            w.setVisible(k == key)
        self.section_btns[key].setChecked(True)
        self.s.set("conv_section", key)

    def section(self) -> str:
        return next((k for k, b in self.section_btns.items() if b.isChecked()), "av")

    def _wire(self) -> None:
        for k, b in self.section_btns.items():
            b.clicked.connect(lambda _=False, key=k: self.show_section(key))
        for rb in self.mode_btns.values():
            rb.toggled.connect(lambda _on: self._apply_mode())
        self.vformat.currentIndexChanged.connect(lambda _: self._apply_mode())
        self.v_codec.currentIndexChanged.connect(lambda _: self._apply_mode())
        self.btn_full.clicked.connect(self.convert_misfits)
        self.btn_misfit_close.clicked.connect(self.misfit_box.hide)
        self.same.toggled.connect(lambda on: self.out.setEnabled(not on))
        self.same.toggled.connect(lambda on: self.s.set("conv_same_dir", bool(on)))
        self.out.setEnabled(not self.same.isChecked())
        self.btn_add.clicked.connect(self._pick)
        self.btn_remove.clicked.connect(self.remove_selected)
        self.btn_clear.clicked.connect(self.clear_rows)
        self.btn_start.clicked.connect(self.start)
        self.btn_cancel.clicked.connect(self.conv.cancel)
        self.btn_open.clicked.connect(self._open)
        self._gpu_ready.connect(self.set_gpu)
        c = self.conv
        c.job_started.connect(lambda i, _: self._set(i, None, "Working…", state="running"))
        c.progress.connect(lambda i, p: self._set(i, p, None))
        c.job_done.connect(lambda i, out: self._set(i, 100, "✔ " + Path(out).name, out, state="done"))
        c.job_failed.connect(lambda i, m: self._set(i, None, "✖ " + m, state="failed"))
        c.log.connect(self.raw.append)
        c.finished.connect(self._finished)

    def mode(self) -> str:
        return next((k for k, rb in self.mode_btns.items() if rb.isChecked()), "audio")

    def _apply_mode(self) -> None:
        m = self.mode()
        video = m in ("shrink", "upscale", "convert")
        for w, show in ((self.fmt_field, m == "audio"), (self.preset_field, m == "shrink"),
                        (self.upscale_field, m == "upscale"), (self.vquality_field, m in ("upscale", "convert")),
                        (self.vformat_field, video), (self.enc_field, video), (self.remux_field, m == "remux")):
            w.setVisible(show)
        self.adv.setVisible(m != "remux")
        self.vadv.setVisible(video)
        self.v_res.setEnabled(m in ("shrink", "convert"))
        fmt = self.vformat.currentData() or "mp4"
        codec = format_codec(fmt, self.v_codec.currentData() or "h264")
        note = VFORMAT_HINTS.get(fmt, "")
        if codec != (self.v_codec.currentData() or "h264"):
            note += f" Video codec: {dict((v, l) for l, v in VCODEC_Q)[codec].split(' (')[0]} for this format."
        self.vformat_hint.setText(note)
        label = dict((v, l) for l, v in VFORMAT_Q).get(fmt, "MP4").split(" (")[0]
        hints = {
            "audio": "Cover art is kept - videos get their embedded art or a frame as the cover.",
            "shrink": f"Re-encodes to a smaller {label} using your graphics card when it can (NVIDIA, AMD or "
                      "Intel), otherwise the CPU. Sizes count the short side, so phone videos work too. "
                      "Audio is 320 kbps unless you change it under Advanced video options.",
            "upscale": f"Enlarges small videos to a {label} with the sharp Lanczos filter (no AI). Already-big "
                       "videos keep their size.",
            "convert": f"Re-encodes into a {label} at the same size (change it under Advanced video options).",
            "remux": "Copies the streams (and any cover picture) into the other container - no quality loss, "
                     "takes seconds. If a file's streams don't fit (e.g. H.264 into WebM), Swale tells you why "
                     "and offers a full convert.",
        }
        self.mode_hint.setText(hints[m])

    def set_gpu(self, enc: str) -> None:
        self.gpu_name = enc or None
        self.encoder.setItemText(1, f"GPU ({encoder_label(enc)})" if enc else "GPU (none found - uses CPU)")

    def set_gpu_status(self, nvenc: bool) -> None:  # kept for compatibility
        pass

    # ---- rows -----------------------------------------------------------------------
    # Every conversion keeps its own row: finished rows are never reused, so converting the
    # same file again (to another format, or the same one) adds a new row underneath.
    ROLE_SRC = Qt.UserRole
    ROLE_STATE = Qt.UserRole + 1      # pending | running | done | failed

    def rows(self) -> list[QTreeWidgetItem]:
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    @staticmethod
    def row_state(row: QTreeWidgetItem) -> str:
        return row.data(0, ConverterTab.ROLE_STATE) or "pending"

    def _new_row(self, path: str, after: QTreeWidgetItem | None = None) -> QTreeWidgetItem:
        row = QTreeWidgetItem([Path(path).name, "", ""])
        row.setData(0, self.ROLE_SRC, path)
        row.setData(0, self.ROLE_STATE, "pending")
        row.setToolTip(0, path)
        self.tree.addTopLevelItem(row)
        bar = QProgressBar()
        bar.setRange(0, 1000)
        self.tree.setItemWidget(row, 1, bar)
        return row

    def add_files(self, paths: list[str]) -> None:
        pending = {r.data(0, self.ROLE_SRC) for r in self.rows() if self.row_state(r) == "pending"}
        for p in paths:
            if p in pending:
                continue
            pending.add(p)
            self._new_row(p)

    def remove_selected(self) -> None:
        for row in self.tree.selectedItems():
            if self.conv.running and row in self._job_rows and self.row_state(row) in ("pending", "running"):
                continue   # can't pull a row out from under a running job
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(row))

    def clear_rows(self) -> None:
        if not self.conv.running:
            self.tree.clear()
            self._job_rows = []
            return
        for row in self.rows():   # while running: clear finished rows only
            if self.row_state(row) in ("done", "failed"):
                self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(row))

    def _pick(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(MEDIA_EXT))
        files, _ = QFileDialog.getOpenFileNames(self, "Add files", str(Path.home()),
                                                f"Media files ({exts});;All files (*)")
        self.add_files(files)

    def _set(self, i: int, pct, text, out=None, state: str | None = None) -> None:
        if not (0 <= i < len(self._job_rows)):
            return
        row = self._job_rows[i]
        if row.treeWidget() is None:   # removed meanwhile
            return
        if pct is not None:
            bar = self.tree.itemWidget(row, 1)
            if isinstance(bar, QProgressBar):
                bar.setValue(int(pct * 10))
            n = max(1, len(self._job_rows))
            self.overall.setValue(int((i * 100 + pct) / n * 10))
        if text is not None:
            row.setText(2, text)
        if out:
            row.setData(2, Qt.UserRole, out)
            row.setToolTip(2, out)
        if state:
            row.setData(0, self.ROLE_STATE, state)

    def _job_for(self, src: str) -> Job:
        m = self.mode()
        quality = {"audio": self.fmt.currentData(), "shrink": self.preset.currentData(), "upscale": "high",
                   "convert": "high", "remux": ""}[m]
        out_dir = "" if self.same.isChecked() else self.out.path()
        return Job(src, m, quality, out_dir, encoder=self.encoder.currentData(), rate=int(self.rate.currentData()),
                   vformat=self.vformat.currentData() or "mp4", vquality=self.vquality.currentData() or "balanced",
                   channels=int(self.channels.currentData()), remux_to=self.remux.currentData(),
                   crf=int(self.v_crf.value()), short_side=int(self.v_res.currentData()),
                   fps=int(self.v_fps.currentData()), vcodec=self.v_codec.currentData(),
                   speed=self.v_speed.currentData(), acodec=self.v_acodec.currentData(),
                   akbps=int(self.v_akbps.currentData()), upscale_to=int(self.upscale.currentData()))

    def _target_label(self) -> str:
        m = self.mode()
        if m == "audio":
            return short_label(self.fmt.currentData())
        fl = (self.vformat.currentData() or "mp4").upper().replace("WEBM", "WebM")
        if m == "shrink":
            return f"smaller {fl}"
        if m == "upscale":
            return f"{self.upscale.currentData()}p {fl}"
        if m == "convert":
            return fl
        return (self.remux.currentData() or "mp4").upper().replace("WEBM", "WebM")

    def plan_rows(self) -> list[QTreeWidgetItem]:
        """Rows to run now: every pending (or failed) row. If there are none, every source that
        was already converted gets a fresh row, so earlier results stay visible."""
        todo = [r for r in self.rows() if self.row_state(r) in ("pending", "failed")]
        if todo:
            return todo
        seen: list[str] = []
        for r in self.rows():
            src = r.data(0, self.ROLE_SRC)
            if src and src not in seen:
                seen.append(src)
        return [self._new_row(src) for src in seen]

    def jobs(self) -> list[Job]:
        """Jobs for the rows that would run now (no rows are added)."""
        todo = [r for r in self.rows() if self.row_state(r) in ("pending", "failed")] or self.rows()
        return [self._job_for(r.data(0, self.ROLE_SRC)) for r in todo]

    def start(self) -> None:
        if self.conv.running:
            return
        if not self.tree.topLevelItemCount():
            self.status.showMessage("Add some files first.", 4000)
            return
        self._job_rows = self.plan_rows()
        jobs = [self._job_for(r.data(0, self.ROLE_SRC)) for r in self._job_rows]
        label = self._target_label()
        for i, row in enumerate(self._job_rows):
            row.setText(0, f"{Path(row.data(0, self.ROLE_SRC)).name}  →  {label}")
            self._set(i, 0, "Waiting", state="pending")
        self.overall.setValue(0)
        self.store_settings()
        self.btn_start.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.conv.start(jobs)

    def _finished(self) -> None:
        self.btn_start.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self._misfit_rows = [self._job_rows[i] for i in self.conv.misfits if 0 <= i < len(self._job_rows)]
        if self._misfit_rows:
            n = len(self._misfit_rows)
            first = self._misfit_rows[0].text(2).lstrip("✖ ").strip()
            self.misfit_text.setText(f"{n} file{'s' if n != 1 else ''} can't change container without "
                                     f"re-encoding. {first}")
            self.misfit_box.show()
        else:
            self.misfit_box.hide()
        self.overall.setValue(1000)
        used = set(self.conv.used_encoders)
        extra = f" (video: {', '.join(encoder_label(e) for e in used)})" if used else ""
        self.status.showMessage("Converter finished." + extra, 8000)

    def _open(self) -> None:
        if not self.same.isChecked():
            open_folder(self.out.path())
            return
        sel = self.tree.selectedItems() or ([self.tree.topLevelItem(0)] if self.tree.topLevelItemCount() else [])
        open_folder(str(Path(sel[0].data(0, Qt.UserRole)).parent) if sel else str(Path.home()))

    def convert_misfits(self) -> int:
        """Re-run the files that didn't fit the new container as a full convert into that format."""
        rows = [r for r in getattr(self, "_misfit_rows", []) if r.treeWidget() is not None]
        if not rows or self.conv.running:
            return 0
        target = self.remux.currentData() or "mp4"
        self.vformat.setCurrentIndex(max(0, self.vformat.findData(target)))
        self.mode_btns["convert"].setChecked(True)
        srcs = [r.data(0, self.ROLE_SRC) for r in rows]
        for r in rows:
            r.setData(0, self.ROLE_STATE, "done")          # keep the explanation row, run fresh rows
        self._job_rows = [self._new_row(src) for src in srcs]
        jobs = [self._job_for(src) for src in srcs]
        label = self._target_label()
        for i, row in enumerate(self._job_rows):
            row.setText(0, f"{Path(row.data(0, self.ROLE_SRC)).name}  →  {label}")
            self._set(i, 0, "Waiting", state="pending")
        self.misfit_box.hide()
        self.btn_start.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.conv.start(jobs)
        return len(jobs)

    def store_settings(self) -> None:
        s = self.s
        s.set("conv_vformat", self.vformat.currentData())
        s.set("conv_vquality", self.vquality.currentData())
        s.set("conv_mode", self.mode())
        s.set("conv_format", self.fmt.currentData())
        s.set("conv_shrink_preset", self.preset.currentData())
        s.set("conv_encoder", self.encoder.currentData())
        s.set("conv_remux_to", self.remux.currentData())
        s.set("conv_same_dir", self.same.isChecked())
        s.set("conv_out_dir", self.out.path())
        s.set("conv_rate", int(self.rate.currentData()))
        s.set("conv_channels", int(self.channels.currentData()))
        s.set("conv_upscale_to", int(self.upscale.currentData()))
        s.set("conv_crf", int(self.v_crf.value()))
        s.set("conv_res", int(self.v_res.currentData()))
        s.set("conv_fps", int(self.v_fps.currentData()))
        s.set("conv_vcodec", self.v_codec.currentData())
        s.set("conv_speed", self.v_speed.currentData())
        s.set("conv_acodec", self.v_acodec.currentData())
        s.set("conv_akbps", int(self.v_akbps.currentData()))
        s.set("conv_video_adv_open", self.vadv.is_open())

    def shutdown(self) -> None:
        self.store_settings()
        self.conv.cancel()
        for sec in (self.gif, self.images):
            sec.shutdown()
