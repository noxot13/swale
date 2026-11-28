"""Converter tab: any audio format, shrink video (GPU/CPU), or change container."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton,
                               QRadioButton, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from swale.core.audio import DEFAULT_FORMAT, fill_format_combo, short_label
from swale.core.converter import MEDIA_EXT, Converter, Job
from swale.core.tools import best_hw_encoder, encoder_label
from swale.ui.widgets import Collapsible, FolderPicker, RawLog, card, h1, muted, open_folder, primary

SHRINK_Q = [("High quality (bigger)", "high"), ("Balanced · max 1080p", "balanced"), ("Small · max 720p", "small"),
            ("Phone · 1080p, 30 fps", "phone_hd"), ("Phone · 720p, 30 fps (smallest)", "phone_small")]
UPSCALE_Q = [("720p", 720), ("1080p (Full HD)", 1080), ("1440p", 1440), ("2160p (4K)", 2160)]
RES_Q = [("Preset size", 0), ("Keep original size", -1), ("2160p", 2160), ("1440p", 1440), ("1080p", 1080),
         ("720p", 720), ("480p", 480), ("360p", 360)]
FPS_Q = [("Preset / original", 0), ("Max 60 fps", 60), ("Max 30 fps", 30), ("Max 24 fps", 24)]
VCODEC_Q = [("H.264 (plays everywhere)", "h264"), ("H.265 / HEVC (smaller)", "hevc"), ("AV1 (smallest, slow)", "av1")]
SPEED_Q = [("Fast", "fast"), ("Medium", "medium"), ("Slow (smaller file)", "slow")]
VAUDIO_Q = [("AAC", "aac"), ("Opus", "opus"), ("MP3", "mp3"), ("Keep original audio (copy)", "copy")]
VKBPS_Q = [("320 kbps", 320), ("256 kbps", 256), ("192 kbps", 192), ("160 kbps", 160), ("128 kbps", 128)]
REMUX_Q = [("MKV → MP4", "mp4"), ("MP4 → MKV", "mkv")]
RATE_Q = [("Keep original", 0), ("48 kHz", 48000), ("44.1 kHz", 44100)]
CHAN_Q = [("Keep original", 0), ("Stereo", 2), ("Mono", 1)]
MODES = [("Convert audio", "audio"), ("Shrink video", "shrink"), ("Upscale video", "upscale"),
         ("Change container (MKV ↔ MP4, fast)", "remux")]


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
        root.addWidget(h1("Converter"))
        root.addWidget(muted("Drop audio or video files (or folders) below, pick what to do, press Start."))

        c, cl = card()
        mrow = QHBoxLayout()
        self.mode_btns: dict[str, QRadioButton] = {}
        g = QButtonGroup(self)
        for label, key in MODES:
            rb = QRadioButton(label)
            g.addButton(rb)
            self.mode_btns[key] = rb
            mrow.addWidget(rb)
        mrow.addStretch(1)
        self.mode_btns.get(self.s.get("conv_mode", "audio"), self.mode_btns["audio"]).setChecked(True)
        cl.addLayout(mrow)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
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
        self.remux = QComboBox()
        for label, key in REMUX_Q:
            self.remux.addItem(label, key)
        self.remux.setCurrentIndex(max(0, self.remux.findData(self.s.get("conv_remux_to", "mp4"))))
        self.encoder = QComboBox()
        self.encoder.addItem("Auto (GPU if available)", "auto")
        self.encoder.addItem("GPU (detecting…)", "gpu")
        self.encoder.addItem("CPU (libx264)", "cpu")
        self.encoder.setCurrentIndex(max(0, self.encoder.findData(self.s.get("conv_encoder", "auto"))))
        self.fmt_row_lbl = QLabel("Format")
        self.preset_lbl = QLabel("Size")
        self.remux_lbl = QLabel("Direction")
        self.enc_lbl = QLabel("Encoder")
        self.upscale_lbl = QLabel("Upscale to")
        form.addRow(self.fmt_row_lbl, self.fmt)
        form.addRow(self.preset_lbl, self.preset)
        form.addRow(self.upscale_lbl, self.upscale)
        form.addRow(self.enc_lbl, self.encoder)
        form.addRow(self.remux_lbl, self.remux)
        cl.addLayout(form)
        self.mode_hint = muted("")
        cl.addWidget(self.mode_hint)

        orow = QHBoxLayout()
        self.same = QCheckBox("Save next to the original")
        self.same.setChecked(bool(self.s.get("conv_same_dir", False)))
        self.out = FolderPicker(self.s.get("conv_out_dir"))
        orow.addWidget(self.same)
        orow.addWidget(self.out, 1)
        cl.addLayout(orow)

        adv = QWidget()
        af = QFormLayout(adv)
        af.setLabelAlignment(Qt.AlignRight)
        self.rate = QComboBox()
        for label, v in RATE_Q:
            self.rate.addItem(label, v)
        self.rate.setCurrentIndex(max(0, self.rate.findData(int(self.s.get("conv_rate", 48000)))))
        self.channels = QComboBox()
        for label, v in CHAN_Q:
            self.channels.addItem(label, v)
        self.channels.setCurrentIndex(max(0, self.channels.findData(int(self.s.get("conv_channels", 2)))))
        af.addRow("Sample rate", self.rate)
        af.addRow("Channels", self.channels)
        self.adv = Collapsible("Advanced", adv, False)
        cl.addWidget(self.adv)

        # Advanced video options (shrink / upscale)
        vadv = QWidget()
        vf = QFormLayout(vadv)
        vf.setLabelAlignment(Qt.AlignRight)

        def combo(items, key, default):
            c = QComboBox()
            for label, v in items:
                c.addItem(label, v)
            c.setCurrentIndex(max(0, c.findData(self.s.get(key, default))))
            return c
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
        self.v_acodec.setToolTip("Keep original audio copies the sound as-is (no quality loss). If it can't go "
                                 "into an MP4, Swale uses AAC 320 kbps instead.")
        self.v_akbps = combo(VKBPS_Q, "conv_akbps", 320)
        vf.addRow("Quality (CRF / CQ)", self.v_crf)
        vf.addRow("Resolution", self.v_res)
        vf.addRow("Frame rate", self.v_fps)
        vf.addRow("Video codec", self.v_codec)
        vf.addRow("Encoder speed", self.v_speed)
        vf.addRow("Audio", self.v_acodec)
        vf.addRow("Audio bitrate", self.v_akbps)
        self.vadv = Collapsible("Advanced video options", vadv, bool(self.s.get("conv_video_adv_open", False)))
        cl.addWidget(self.vadv)
        root.addWidget(c)

        fc, fl = card()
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
        fl.addWidget(muted("Drag & drop files here"))
        fl.addWidget(self.tree, 1)
        brow = QHBoxLayout()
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
        fl.addLayout(brow)
        self.overall = QProgressBar()
        self.overall.setRange(0, 1000)
        fl.addWidget(self.overall)
        root.addWidget(fc, 1)
        self.raw = RawLog()
        root.addWidget(self.raw)

    def _wire(self) -> None:
        for rb in self.mode_btns.values():
            rb.toggled.connect(lambda _on: self._apply_mode())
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
        video = m in ("shrink", "upscale")
        for w, show in ((self.fmt, m == "audio"), (self.fmt_row_lbl, m == "audio"),
                        (self.preset, m == "shrink"), (self.preset_lbl, m == "shrink"),
                        (self.upscale, m == "upscale"), (self.upscale_lbl, m == "upscale"),
                        (self.encoder, video), (self.enc_lbl, video),
                        (self.remux, m == "remux"), (self.remux_lbl, m == "remux")):
            w.setVisible(show)
        self.adv.setVisible(m != "remux")
        self.vadv.setVisible(video)
        self.v_res.setEnabled(m == "shrink")
        hints = {
            "audio": "Default: MP3 320 kbps. Cover art is kept - videos get their embedded art or a frame as the cover.",
            "shrink": "Re-encodes to a smaller MP4 using your graphics card when it can (NVIDIA, AMD or "
                      "Intel), otherwise the CPU. Sizes count the short side, so phone videos work too. "
                      "Audio is AAC 320 kbps unless you change it under Advanced video options.",
            "upscale": "Enlarges small videos with the sharp Lanczos filter (no AI). Already-big videos keep "
                       "their size.",
            "remux": "Copies the streams (and any cover picture) into the other container - no quality loss, takes seconds.",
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
                   "remux": ""}[m]
        out_dir = "" if self.same.isChecked() else self.out.path()
        return Job(src, m, quality, out_dir, encoder=self.encoder.currentData(), rate=int(self.rate.currentData()),
                   channels=int(self.channels.currentData()), remux_to=self.remux.currentData(),
                   crf=int(self.v_crf.value()), short_side=int(self.v_res.currentData()),
                   fps=int(self.v_fps.currentData()), vcodec=self.v_codec.currentData(),
                   speed=self.v_speed.currentData(), acodec=self.v_acodec.currentData(),
                   akbps=int(self.v_akbps.currentData()), upscale_to=int(self.upscale.currentData()))

    def _target_label(self) -> str:
        m = self.mode()
        if m == "audio":
            return short_label(self.fmt.currentData())
        if m == "shrink":
            return "smaller MP4"
        if m == "upscale":
            return f"{self.upscale.currentData()}p MP4"
        return self.remux.currentData().upper()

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

    def store_settings(self) -> None:
        s = self.s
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
