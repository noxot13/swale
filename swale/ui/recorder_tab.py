"""Recorder tab: capture what the computer is playing, split into tracks."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from swale.core.audio import CHANNEL_CHOICES, DEFAULT_FORMAT, RATES, fill_format_combo
from swale.core.recorder import Recorder, RecorderConfig
from swale.platform import get_platform
from swale.ui.widgets import (Collapsible, FolderPicker, LevelMeter, card, h1, muted, open_folder,
                              primary)

SPLIT_MODES = [
    ("Split when song title changes", "title"),
    ("Split on silence", "silence"),
    ("One continuous file", "none"),
]
SPLIT_HINTS = {
    "title": "Uses the player's 'now playing' info, so quiet passages never cut a song in two. "
             "If no title is found, you get one continuous file.",
    "silence": "Starts a new file after a gap of quiet. Good for players that don't share song titles.",
    "none": "Everything goes into one file until you press Stop.",
}


def _fmt_time(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:d}:{sec // 60 % 60:02d}:{sec % 60:02d}"


class RecorderTab(QWidget):
    title = "Recorder"
    icon = "media-record"
    _sources_ready = Signal(object, str)

    def __init__(self, settings, status, parent=None):
        super().__init__(parent)
        self.s = settings
        self.status = status
        self.rec = Recorder(self)
        self._build()
        self._wire()
        self._split_changed()
        self.refresh_sources()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        root.addWidget(h1("Recorder"))
        root.addWidget(muted("Records whatever your computer is playing - streaming music, a browser tab, "
                             "any app - and saves each song as its own file."))

        c, cl = card()
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        src_row = QHBoxLayout()
        self.source = QComboBox()
        self.source.setMinimumWidth(320)
        self.btn_refresh = QPushButton("Refresh")
        src_row.addWidget(self.source, 1)
        src_row.addWidget(self.btn_refresh)
        form.addRow("Record from", src_row)
        self.fmt = QComboBox()
        fill_format_combo(self.fmt, self.s.get("rec_format", DEFAULT_FORMAT))
        form.addRow("Save as", self.fmt)
        self.split_mode = QComboBox()
        for label, key in SPLIT_MODES:
            self.split_mode.addItem(label, key)
        self.split_mode.setCurrentIndex(max(0, self.split_mode.findData(self.s.get("rec_split_mode", "title"))))
        form.addRow("Tracks", self.split_mode)
        self.out = FolderPicker(self.s.get("rec_dir"))
        form.addRow("Folder", self.out)
        cl.addLayout(form)
        self.split_hint = muted("")
        cl.addWidget(self.split_hint)

        # silence controls (only for "Split on silence")
        self.silence_box = QWidget()
        sf = QFormLayout(self.silence_box)
        sf.setContentsMargins(0, 0, 0, 0)
        sf.setLabelAlignment(Qt.AlignRight)
        self.sil_db = QSpinBox()
        self.sil_db.setRange(-90, -10)
        self.sil_db.setSuffix(" dB")
        self.sil_db.setValue(int(self.s.get("rec_silence_db")))
        self.sil_sec = QDoubleSpinBox()
        self.sil_sec.setRange(0.3, 10)
        self.sil_sec.setSingleStep(0.1)
        self.sil_sec.setSuffix(" s")
        self.sil_sec.setValue(float(self.s.get("rec_silence_sec")))
        self.min_len = QSpinBox()
        self.min_len.setRange(1, 120)
        self.min_len.setSuffix(" s")
        self.min_len.setValue(int(self.s.get("rec_min_track_sec")))
        sf.addRow("Silence below", self.sil_db)
        sf.addRow("…lasting at least", self.sil_sec)
        sf.addRow("Ignore clips shorter than", self.min_len)
        cl.addWidget(self.silence_box)

        adv = QWidget()
        af = QFormLayout(adv)
        af.setLabelAlignment(Qt.AlignRight)
        self.rate = QComboBox()
        for label, v in RATES:
            self.rate.addItem(label, v)
        self.rate.setCurrentIndex(max(0, self.rate.findData(int(self.s.get("rec_rate", 48000)))))
        self.channels = QComboBox()
        for label, v in CHANNEL_CHOICES:
            self.channels.addItem(label, v)
        self.channels.setCurrentIndex(max(0, self.channels.findData(int(self.s.get("rec_channels", 2)))))
        self.tag = QCheckBox("Add artist, title, album and cover art from the player")
        self.tag.setChecked(bool(self.s.get("rec_tag", True)))
        af.addRow("Sample rate", self.rate)
        af.addRow("Channels", self.channels)
        af.addRow("", self.tag)
        cl.addWidget(Collapsible("Advanced", adv, False))
        root.addWidget(c)

        lc, ll = card()
        top = QHBoxLayout()
        self.dot = QLabel("●")
        self.dot.setStyleSheet("color:#5d656e; font-size:14pt;")
        self.state = QLabel("Ready")
        self.state.setStyleSheet("font-weight:600;")
        self.clock = QLabel("0:00:00")
        self.clock.setStyleSheet("font-size:14pt;")
        top.addWidget(self.dot)
        top.addWidget(self.state, 1)
        top.addWidget(self.clock)
        ll.addLayout(top)
        self.track = QLabel("Now playing: —")
        self.track.setWordWrap(True)
        ll.addWidget(self.track)
        self.meter = LevelMeter()
        self.meter.threshold = float(self.sil_db.value())
        ll.addWidget(self.meter)
        brow = QHBoxLayout()
        self.btn_start = primary("●  Start recording")
        self.btn_stop = QPushButton("■  Stop")
        self.btn_stop.setEnabled(False)
        self.btn_open = QPushButton("Open folder")
        brow.addWidget(self.btn_start)
        brow.addWidget(self.btn_stop)
        brow.addStretch(1)
        brow.addWidget(self.btn_open)
        ll.addLayout(brow)
        self.rec_hint = muted("")
        self.rec_hint.hide()
        ll.addWidget(self.rec_hint)
        root.addWidget(lc)

        fc, fl = card()
        fl.addWidget(QLabel("Saved this session"))
        self.saved = QListWidget()
        self.saved.setMinimumHeight(100)
        fl.addWidget(self.saved, 1)
        root.addWidget(fc, 1)
        self.hint = muted("")
        root.addWidget(self.hint)

    def _wire(self) -> None:
        self.btn_refresh.clicked.connect(self.refresh_sources)
        self.btn_start.clicked.connect(self.start)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_open.clicked.connect(lambda: open_folder(self.out.path()))
        self.split_mode.currentIndexChanged.connect(self._split_changed)
        self.sil_db.valueChanged.connect(lambda v: setattr(self.meter, "threshold", float(v)))
        self.saved.itemDoubleClicked.connect(lambda it: get_platform().open_path(it.data(Qt.UserRole)))
        r = self.rec
        r.level.connect(self.meter.set_level)
        r.elapsed.connect(lambda s: self.clock.setText(_fmt_time(s)))
        r.status.connect(self.state.setText)
        r.track_changed.connect(lambda t: self.track.setText(f"Now playing: {t or '—'}"))
        r.track_saved.connect(self._on_saved)
        r.error.connect(lambda m: (self.status.showMessage(m, 10000), self.hint.setText("⚠ " + m)))
        r.hint.connect(self._show_rec_hint)
        r.running_changed.connect(self._on_running)
        self._sources_ready.connect(self._fill_sources)

    def _split_changed(self, *_):
        mode = self.split_mode.currentData()
        self.silence_box.setVisible(mode == "silence")
        self.meter.threshold = float(self.sil_db.value()) if mode == "silence" else -200.0
        self.meter.update()
        self.split_hint.setText(SPLIT_HINTS.get(mode, ""))

    def _show_rec_hint(self, text: str) -> None:
        self.rec_hint.setText(text)
        self.rec_hint.show()

    def refresh_sources(self) -> None:
        self.source.clear()
        self.source.addItem("Looking for audio outputs…", "")

        def work():
            plat = get_platform()
            srcs = plat.list_monitor_sources()
            info = f"{plat.audio_system()} · capture via {', '.join(plat.capture_backends()) or 'nothing found'}"
            meth = plat.now_playing_methods()
            info += " · song info via " + (" / ".join(meth) if meth else "none (timestamp names)")
            self._sources_ready.emit(srcs, info)
        threading.Thread(target=work, daemon=True).start()

    def _fill_sources(self, srcs, info: str) -> None:
        self.source.clear()
        for s in srcs:
            self.source.addItem(s.label, s.id)
        want = self.s.get("rec_source")
        idx = self.source.findData(want) if want else -1
        self.source.setCurrentIndex(idx if idx >= 0 else 0)
        self.hint.setText(info)

    def config(self) -> RecorderConfig:
        mode = self.split_mode.currentData()
        return RecorderConfig(source=self.source.currentData() or "@DEFAULT_MONITOR@",
                              fmt=self.fmt.currentData(), out_dir=self.out.path(), split_mode=mode,
                              silence_db=float(self.sil_db.value()), silence_sec=float(self.sil_sec.value()),
                              mpris_names=True,
                              min_track_sec=float(self.min_len.value()) if mode == "silence" else 5.0,
                              rate=int(self.rate.currentData()), channels=int(self.channels.currentData()),
                              tag=self.tag.isChecked())

    def start(self) -> None:
        self.store_settings()
        Path(self.out.path()).expanduser().mkdir(parents=True, exist_ok=True)
        self.rec_hint.hide()
        self.rec.start(self.config())

    def stop(self) -> None:
        self.rec.stop()

    def _on_running(self, on: bool) -> None:
        self.btn_start.setEnabled(not on)
        self.btn_stop.setEnabled(on)
        for w in (self.source, self.fmt, self.split_mode, self.rate, self.channels):
            w.setEnabled(not on)
        self.dot.setStyleSheet(f"color:{'#e05a5a' if on else '#5d656e'}; font-size:14pt;")
        if not on:
            self.meter.set_level(-120)
            n = len(self.rec.saved)
            self.status.showMessage(f"Recording stopped - {n} file(s) saved.", 8000)

    def _on_saved(self, path: str) -> None:
        it = QListWidgetItem(Path(path).name)
        it.setData(Qt.UserRole, path)
        it.setToolTip(path)
        self.saved.insertItem(0, it)
        self.status.showMessage(f"Saved {Path(path).name}", 6000)

    def store_settings(self) -> None:
        self.s.set("rec_source", self.source.currentData() or "")
        self.s.set("rec_format", self.fmt.currentData())
        self.s.set("rec_dir", self.out.path())
        self.s.set("rec_split_mode", self.split_mode.currentData())
        self.s.set("rec_silence_db", self.sil_db.value())
        self.s.set("rec_silence_sec", self.sil_sec.value())
        self.s.set("rec_min_track_sec", self.min_len.value())
        self.s.set("rec_rate", int(self.rate.currentData()))
        self.s.set("rec_channels", int(self.channels.currentData()))
        self.s.set("rec_tag", self.tag.isChecked())

    def shutdown(self) -> None:
        self.store_settings()
        if self.rec.running:
            self.rec.stop()
            self.rec.wait(10)
