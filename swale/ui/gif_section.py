"""Converter → GIF: make a GIF or animated WebP from part of a video, or turn a GIF / animated WebP
into an MP4 or WebM video. Watch the clip, set where it starts and ends, pick size and frame rate."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QMovie, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QProgressBar, QPushButton, QRadioButton, QSizePolicy, QSlider,
                               QVBoxLayout, QWidget)

from swale.core import gif as G
from swale.ui.cards import Card, CardArea, help_label
from swale.ui.widgets import FolderPicker, open_folder, primary

try:  # Qt Multimedia plays the clip; without it the preview shows still frames from ffmpeg
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
    HAVE_MULTIMEDIA = True
except Exception:  # noqa: BLE001
    HAVE_MULTIMEDIA = False

FPS_Q = [5, 8, 10, 12, 15, 20, 24, 25, 30, 50, 60]
WIDTH_Q = [("Original size", 0), ("1280 px", 1280), ("1080 px", 1080), ("960 px", 960), ("800 px", 800),
           ("720 px", 720), ("640 px", 640), ("480 px", 480), ("400 px", 400), ("320 px", 320), ("240 px", 240)]
QUALITY_Q = [("High quality", "high"), ("Balanced", "balanced"), ("Smaller file", "small")]
SRC_FILTER = ("Videos, GIFs and animated pictures (" + " ".join("*" + e for e in sorted(G.VIDEO_IN)) + ")"
              ";;All files (*)")


class FrameView(QWidget):
    """Draws the current frame, kept in proportion. A plain painted widget (no native video window),
    so it scrolls and clips like everything else on the page."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._img: QImage | None = None
        self._text = "No clip"
        self.setAttribute(Qt.WA_OpaquePaintEvent)

    MAX_H = 460

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, w: int) -> int:  # noqa: N802 - 16:9, never taller than MAX_H
        return max(self.minimumHeight(), min(self.MAX_H, w * 9 // 16))

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(560, 315)

    def set_image(self, img: QImage | None) -> None:
        self._img = img if img is not None and not img.isNull() else None
        self.update()

    def setText(self, text: str) -> None:  # noqa: N802 - like QLabel
        self._img = None
        self._text = text
        self.update()

    def setPixmap(self, pm: QPixmap) -> None:  # noqa: N802 - like QLabel
        self.set_image(pm.toImage())

    def has_image(self) -> bool:
        return self._img is not None

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0b1416"))
        if self._img is not None:
            sz = self._img.size().scaled(self.size(), Qt.KeepAspectRatio)
            x, y = (self.width() - sz.width()) // 2, (self.height() - sz.height()) // 2
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(QRect(x, y, sz.width(), sz.height()), self._img)
        else:
            p.setPen(QColor("#8a979c"))
            p.drawText(self.rect(), Qt.AlignCenter, self._text)
        p.end()


class Player(QWidget):
    """A clip with a timeline. Qt Multimedia when present, else still frames grabbed by ffmpeg."""
    durationChanged = Signal(int)          # ms
    positionChanged = Signal(int)          # ms
    _frame = Signal(int, bytes)

    def __init__(self, parent=None, min_h: int = 220):
        super().__init__(parent)
        self.path = ""
        self._duration = 0
        self._pos = 0
        self._loop: tuple[int, int] | None = None
        self._gen = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.player = None
        self.view = FrameView()
        if HAVE_MULTIMEDIA:
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.audio.setMuted(True)
            self.player.setAudioOutput(self.audio)
            self.sink = QVideoSink(self)
            self.sink.videoFrameChanged.connect(self._video_frame)
            self.player.setVideoSink(self.sink)
            self.player.durationChanged.connect(self._dur)
            self.player.positionChanged.connect(self._moved)
            self.player.playbackStateChanged.connect(lambda _s: self._sync_play())
            self.player.mediaStatusChanged.connect(self._status)
        else:
            self._still = QTimer(self)
            self._still.setSingleShot(True)
            self._still.setInterval(120)
            self._still.timeout.connect(self._grab)
            self._frame.connect(self._show_frame)
        self.view.setMinimumHeight(min_h)
        sp = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        sp.setHeightForWidth(True)
        self.view.setSizePolicy(sp)
        lay.addWidget(self.view)
        row = QHBoxLayout()
        self.btn_play = QPushButton("Play")
        self.btn_play.setEnabled(HAVE_MULTIMEDIA)
        self.btn_play.setToolTip("" if HAVE_MULTIMEDIA else "Playback needs Qt Multimedia - drag the timeline "
                                 "to see still frames.")
        self.timeline = QSlider(Qt.Horizontal)
        self.timeline.setRange(0, 0)
        self.timeline.setFocusPolicy(Qt.StrongFocus)
        self.clock = QLabel("0:00.0 / 0:00.0")
        self.clock.setMinimumWidth(120)
        self.btn_sound = QCheckBox("Sound")
        self.btn_sound.setVisible(HAVE_MULTIMEDIA)
        row.addWidget(self.btn_play)
        row.addWidget(self.timeline, 1)
        row.addWidget(self.clock)
        row.addWidget(self.btn_sound)
        lay.addLayout(row)
        self.btn_play.clicked.connect(self.toggle)
        self.timeline.sliderMoved.connect(self.set_position)
        self.timeline.valueChanged.connect(self._slider_value)
        self.btn_sound.toggled.connect(lambda on: HAVE_MULTIMEDIA and self.audio.setMuted(not on))

    # ---- source
    def load(self, path: str) -> None:
        self.path = path or ""
        self._pos = 0
        self._loop = None
        self.view.setText("Loading…" if self.path else "No clip")
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl.fromLocalFile(self.path) if self.path else QUrl())
        else:
            self._still.start()
        if self.path:
            threading.Thread(target=self._probe, args=(self.path, self._next_gen()), daemon=True).start()
        self._clock()

    def _next_gen(self) -> int:
        self._gen += 1
        return self._gen

    def _probe(self, path: str, gen: int) -> None:
        from swale.core.converter import probe_duration
        try:
            if G.is_animated_webp(path):
                from PIL import Image, ImageSequence
                with Image.open(path) as im:
                    sec = sum((fr.info.get("duration") or 100) for fr in ImageSequence.Iterator(im)) / 1000.0
            else:
                sec = probe_duration(path)
        except Exception:  # noqa: BLE001
            sec = 0.0
        if gen == self._gen and sec > 0:
            self._frame.emit(-int(sec * 1000), b"")      # negative = duration from the probe

    def duration(self) -> int:
        return self._duration

    def position(self) -> int:
        return self._pos

    # ---- playback
    def toggle(self) -> None:
        if self.player is None or not self.path:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def play_range(self, start_ms: int, end_ms: int) -> None:
        if self.player is None or not self.path:
            return
        self._loop = (start_ms, end_ms) if end_ms > start_ms else None
        self.player.setPosition(start_ms)
        self.player.play()

    def stop(self) -> None:
        self._loop = None
        if self.player is not None:
            self.player.stop()

    def _video_frame(self, frame) -> None:
        if not self.isVisible() or not frame.isValid():
            return
        img = frame.toImage()
        if img.width() > 2 * max(1, self.view.width()):        # keep the copy small (4K sources)
            img = img.scaledToWidth(2 * self.view.width(), Qt.SmoothTransformation)
        self.view.set_image(img)

    def _status(self, st) -> None:
        # a stopped player shows no picture; paused, it shows the frame at the position
        if st == QMediaPlayer.LoadedMedia and self.player.playbackState() == QMediaPlayer.StoppedState:
            self.player.pause()

    def set_position(self, ms: int) -> None:
        self._pos = max(0, int(ms))
        if self.player is not None:
            if self.player.playbackState() == QMediaPlayer.StoppedState and self.path:
                self.player.pause()
            self.player.setPosition(self._pos)
        else:
            self._still.start()
        self._clock()

    def _sync_play(self) -> None:
        playing = self.player is not None and self.player.playbackState() == QMediaPlayer.PlayingState
        self.btn_play.setText("Pause" if playing else "Play")
        if not playing:
            self._loop = None

    def _dur(self, ms: int) -> None:
        if ms > 0:
            self._set_duration(ms)

    def _set_duration(self, ms: int) -> None:
        if ms <= 0 or (self._duration and abs(ms - self._duration) < 50):
            return
        self._duration = int(ms)
        self.timeline.blockSignals(True)
        self.timeline.setRange(0, self._duration)
        self.timeline.blockSignals(False)
        self._clock()
        self.durationChanged.emit(self._duration)

    def _moved(self, ms: int) -> None:
        self._pos = int(ms)
        if self._loop and ms >= self._loop[1]:
            self.player.setPosition(self._loop[0])
        if not self.timeline.isSliderDown():
            self.timeline.blockSignals(True)
            self.timeline.setValue(int(ms))
            self.timeline.blockSignals(False)
        self._clock()
        self.positionChanged.emit(int(ms))

    def _slider_value(self, v: int) -> None:
        if not self.timeline.isSliderDown():   # keyboard / click on the groove
            self.set_position(v)
            self.positionChanged.emit(int(v))

    def _clock(self) -> None:
        self.clock.setText(f"{G.fmt_time(self._pos / 1000)} / {G.fmt_time(self._duration / 1000)}")

    # ---- still frames (no Qt Multimedia)
    def _grab(self) -> None:
        if not self.path:
            self.view.setText("No clip")
            return
        gen, path, t = self._gen, self.path, self._pos / 1000

        def run():
            self._frame.emit(gen, G.grab_frame(path, t, max(320, self.view.width())))
        threading.Thread(target=run, daemon=True).start()

    def _show_frame(self, gen: int, data: bytes) -> None:
        if gen < 0:
            self._set_duration(-gen)
            return
        if gen != self._gen or self.player is not None:
            return
        img = QImage()
        if data and img.loadFromData(data):
            self.view.set_image(img)
        else:
            self.view.setText("Can't show this frame")


class GifSection(QWidget):
    _job_done = Signal(str)

    def __init__(self, settings, status, raw, parent=None):
        super().__init__(parent)
        self.s = settings
        self.status = status
        self.raw = raw
        self.src = ""
        self.result = ""
        self.job = G.GifJob(self)
        self._movie: QMovie | None = None
        self._build()
        self._wire()
        self._apply_output()

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.area = CardArea("converter-gif", self.s)
        lay.addWidget(self.area, 1)

        # ---- clip
        c = Card("gif-clip", "Clip")
        self.clip_card = c
        prow = QHBoxLayout()
        self.src_edit = QLineEdit()
        self.src_edit.setPlaceholderText("A video, GIF or animated WebP - or drop it here")
        self.src_edit.setReadOnly(True)
        self.btn_pick = QPushButton("Choose…")
        prow.addWidget(self.src_edit, 1)
        prow.addWidget(self.btn_pick)
        c.field("File", prow, max_width=None)
        self.player = Player()
        c.add(self.player)
        trow = QHBoxLayout()
        self.start = QDoubleSpinBox()
        self.end = QDoubleSpinBox()
        for sb in (self.start, self.end):
            sb.setDecimals(2)
            sb.setSingleStep(0.1)
            sb.setSuffix(" s")
            sb.setRange(0, 0)
            sb.setMinimumWidth(110)
        self.end.setSpecialValueText("End of clip")
        self.btn_set_start = QPushButton("Set start")
        self.btn_set_start.setToolTip("Start at the spot shown in the preview")
        self.btn_set_end = QPushButton("Set end")
        self.btn_set_end.setToolTip("End at the spot shown in the preview")
        self.btn_play_sel = QPushButton("Play selection")
        self.btn_play_sel.setEnabled(HAVE_MULTIMEDIA)
        self.btn_whole = QPushButton("Whole clip")
        for lbl, w in (("Start", self.start), ("End", self.end)):
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(QLabel(lbl))
            col.addWidget(w)
            trow.addLayout(col)
        trow.addStretch(1)
        c.add_layout(trow)
        b2 = QHBoxLayout()
        for b in (self.btn_set_start, self.btn_set_end, self.btn_play_sel, self.btn_whole):
            b2.addWidget(b)
        b2.addStretch(1)
        c.add_layout(b2)
        self.sel_info = help_label("")
        c.add(self.sel_info)
        self.area.add_card(c, 0, 10)

        # ---- settings
        o = Card("gif-settings", "Make")
        self.settings_card = o
        orow = QHBoxLayout()
        self.out_btns: dict[str, QRadioButton] = {}
        g = QButtonGroup(self)
        for key in G.OUTPUTS:
            rb = QRadioButton(G.OUTPUT_LABELS[key])
            g.addButton(rb)
            self.out_btns[key] = rb
            orow.addWidget(rb)
        orow.addStretch(1)
        self.out_btns.get(self.s.get("gif_output", "gif"), self.out_btns["gif"]).setChecked(True)
        o.field("Make a", orow, max_width=None)
        self.out_hint = help_label("")
        o.add(self.out_hint)
        self.fps = QComboBox()
        self.fps.addItem("Keep original", 0)
        for f in FPS_Q:
            self.fps.addItem(f"{f} fps", f)
        self.size_box = QComboBox()
        for label, v in WIDTH_Q:
            self.size_box.addItem(label, v)
        self.quality = QComboBox()
        for label, v in QUALITY_Q:
            self.quality.addItem(label, v)
        self.fps.setCurrentIndex(max(0, self.fps.findData(int(self.s.get("gif_fps", 15)))))
        self.size_box.setCurrentIndex(max(0, self.size_box.findData(int(self.s.get("gif_width", 480)))))
        self.quality.setCurrentIndex(max(0, self.quality.findData(self.s.get("gif_quality", "balanced"))))
        self.fps_field = o.field("Frame rate", self.fps, "Fewer frames per second = smaller file.", max_width=320)
        self.width_field = o.field("Width", self.size_box, "The height follows.", max_width=320)
        self.quality_field = o.field("Quality", self.quality, help_label(""), max_width=320)
        self.quality_hint = self.quality_field.help
        self.loop = QCheckBox("Loop forever")
        self.loop.setChecked(bool(self.s.get("gif_loop", True)))
        o.add(self.loop)
        srow = QVBoxLayout()
        self.same = QCheckBox("Save next to the original")
        self.same.setChecked(bool(self.s.get("gif_same_dir", True)))
        self.out = FolderPicker(self.s.get("gif_out_dir") or self.s.get("conv_out_dir") or "")
        srow.addWidget(self.same)
        srow.addWidget(self.out)
        o.field("Save to", srow, max_width=None)
        self.estimate = help_label("")
        o.add(self.estimate)
        brow = QHBoxLayout()
        self.btn_make = primary("Make GIF")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        brow.addStretch(1)
        brow.addWidget(self.btn_cancel)
        brow.addWidget(self.btn_make)
        o.add_layout(brow)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        o.add(self.progress)
        self.area.add_card(o, 1, 20)

        # ---- result
        r = Card("gif-result", "Result")
        self.result_card = r
        self.result_view = QLabel("Nothing made yet")
        self.result_view.setAlignment(Qt.AlignCenter)
        self.result_view.setMinimumHeight(160)
        self.result_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.result_view.setStyleSheet("background: #0b1416; border-radius: 8px;")
        r.add(self.result_view, 1)
        self.result_player = Player(min_h=160) if HAVE_MULTIMEDIA else None
        if self.result_player is not None:
            self.result_player.hide()
            r.add(self.result_player, 1)
        self.result_info = help_label("")
        r.add(self.result_info)
        rrow = QHBoxLayout()
        self.btn_open = QPushButton("Open")
        self.btn_folder = QPushButton("Open folder")
        self.btn_again = QPushButton("Use as the clip")
        self.btn_again.setToolTip("Load the result above, e.g. to turn the GIF into a video")
        for b in (self.btn_open, self.btn_folder, self.btn_again):
            b.setEnabled(False)
            rrow.addWidget(b)
        rrow.addStretch(1)
        r.add_layout(rrow)
        self.area.add_card(r, 1, 30)
        self.setAcceptDrops(True)

    def _wire(self) -> None:
        self.btn_pick.clicked.connect(self._pick)
        self.player.durationChanged.connect(self._duration)
        self.btn_set_start.clicked.connect(self.set_start_here)
        self.btn_set_end.clicked.connect(self.set_end_here)
        self.btn_whole.clicked.connect(self.whole_clip)
        self.btn_play_sel.clicked.connect(lambda: self.player.play_range(int(self.start.value() * 1000),
                                                                         int(self._end_s() * 1000)))
        self.start.valueChanged.connect(lambda _v: self._update_info())
        self.end.valueChanged.connect(lambda _v: self._update_info())
        for rb in self.out_btns.values():
            rb.toggled.connect(lambda _on: self._apply_output())
        for cb in (self.fps, self.size_box, self.quality):
            cb.currentIndexChanged.connect(lambda _i: self._apply_output())
        self.same.toggled.connect(lambda on: self.out.setEnabled(not on))
        self.out.setEnabled(not self.same.isChecked())
        self.btn_make.clicked.connect(self.make)
        self.btn_cancel.clicked.connect(self.job.cancel)
        self.job.progress.connect(self._progress)
        self.job.log.connect(self._log)
        self.job.done.connect(self._done)
        self.job.failed.connect(self._failed)
        self.btn_open.clicked.connect(lambda: self.result and QDesktopServices.openUrl(
            QUrl.fromLocalFile(self.result)))
        self.btn_folder.clicked.connect(lambda: self.result and open_folder(str(Path(self.result).parent)))
        self.btn_again.clicked.connect(lambda: self.result and self.load(self.result))

    # ------------------------------------------------------------------ source / range
    def _pick(self) -> None:
        start = str(Path(self.src).parent) if self.src else str(Path.home())
        p, _ = QFileDialog.getOpenFileName(self, "Choose a video, GIF or animated WebP", start, SRC_FILTER)
        if p:
            self.load(p)

    def dragEnterEvent(self, e):
        e.acceptProposedAction() if e.mimeData().hasUrls() else e.ignore()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if Path(u.toLocalFile()).is_file():
                self.load(u.toLocalFile())
                break
        e.acceptProposedAction()

    def load(self, path: str) -> None:
        self.src = str(path)
        self.src_edit.setText(self.src)
        for sb in (self.start, self.end):
            sb.blockSignals(True)
            sb.setRange(0, 0)
            sb.setValue(0)
            sb.blockSignals(False)
        self.player.load(self.src)
        suffix = Path(self.src).suffix.lower()
        if suffix in (".gif", ".webp", ".apng") and self.output() in ("gif", "webp"):
            self.out_btns["mp4"].setChecked(True)          # an animation in: a video out is the usual wish
        self._update_info()

    def _duration(self, ms: int) -> None:
        sec = ms / 1000
        for sb in (self.start, self.end):
            sb.blockSignals(True)
            sb.setRange(0, sec)
            sb.blockSignals(False)
        self._update_info()

    def _end_s(self) -> float:
        e = self.end.value()
        return e if e > 0 else self.player.duration() / 1000

    def set_start_here(self) -> None:
        t = self.player.position() / 1000
        self.start.setValue(t)
        if self.end.value() and self.end.value() <= t:
            self.end.setValue(0)

    def set_end_here(self) -> None:
        t = self.player.position() / 1000
        if t <= self.start.value():
            self.status.showMessage("The end has to come after the start.", 4000)
            return
        self.end.setValue(t)

    def whole_clip(self) -> None:
        self.start.setValue(0)
        self.end.setValue(0)

    def span(self) -> float:
        return max(0.0, self._end_s() - self.start.value())

    def _update_info(self) -> None:
        if not self.src:
            self.sel_info.setText("Choose a clip, play it or drag the timeline, then press Set start / Set end.")
        else:
            self.sel_info.setText(f"Selection: {G.fmt_time(self.start.value())} → {G.fmt_time(self._end_s())}"
                                  f"  ({self.span():.1f} s)")
        self._estimate()

    # ------------------------------------------------------------------ options
    def output(self) -> str:
        return next((k for k, b in self.out_btns.items() if b.isChecked()), "gif")

    def _apply_output(self) -> None:
        fmt = self.output()
        anim = fmt in ("gif", "webp")
        self.btn_make.setText(f"Make {G.OUTPUT_LABELS[fmt]}" if anim else f"Make {fmt.upper()}")
        self.loop.setVisible(anim)
        self.out_hint.setText({
            "gif": "Plays everywhere. Colours are picked for this clip (palettegen + paletteuse).",
            "webp": "Animated WebP: full colour, usually much smaller than a GIF. Browsers, chat apps and most "
                    "image viewers play it.",
            "mp4": "A small MP4 video (H.264) - also turns a GIF or animated WebP into a video.",
            "webm": "A WebM video (VP9 + Opus) - also turns a GIF or animated WebP into a video."}[fmt])
        self.quality_hint.setText({
            "gif": {"high": "256 colours, smooth dithering. Biggest file.",
                    "balanced": "256 colours, tuned for movement.",
                    "small": "128 colours, pattern dithering, only changed areas redrawn."},
            "webp": {"high": "WebP quality 85.", "balanced": "WebP quality 70.", "small": "WebP quality 50."},
            "mp4": {"high": "CRF 18.", "balanced": "CRF 23.", "small": "CRF 28."},
            "webm": {"high": "CRF 27.", "balanced": "CRF 32.", "small": "CRF 37."}}[fmt][self.quality.currentData()])
        self._estimate()

    def _estimate(self) -> None:
        span, fps = self.span(), self.fps.currentData() or 0
        if not self.src or span <= 0:
            self.estimate.setText("")
            return
        frames = f"about {int(span * fps)} frames" if fps else "original frame rate"
        w = self.size_box.currentData() or 0
        self.estimate.setText(f"{span:.1f} s · {frames} · " + (f"{w} px wide" if w else "original size"))

    def options(self) -> dict:
        return dict(start=round(self.start.value(), 3), end=round(self.end.value(), 3),
                    fps=self.fps.currentData() or 0, width=self.size_box.currentData() or 0,
                    quality=self.quality.currentData() or "balanced", loop=self.loop.isChecked(),
                    duration=self.player.duration() / 1000)

    # ------------------------------------------------------------------ run
    def make(self) -> str | None:
        if not self.src or not Path(self.src).is_file():
            self.status.showMessage("Choose a clip first.", 4000)
            return None
        if self.job.running:
            return None
        if self.end.value() and self.end.value() <= self.start.value():
            self.status.showMessage("The end has to come after the start.", 4000)
            return None
        fmt = self.output()
        out = str(G.out_path(self.src, fmt, "" if self.same.isChecked() else self.out.path()))
        self.store_settings()
        self.progress.setValue(0)
        self.btn_make.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.status.showMessage(f"Making {Path(out).name}…", 4000)
        self.job.start(self.src, fmt, out, **self.options())
        return out

    def _progress(self, pct: float) -> None:
        self.progress.setValue(int(pct * 10))

    def _log(self, line: str) -> None:
        self.raw.append(line)

    def _failed(self, msg: str) -> None:
        self.btn_make.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.progress.setValue(0)
        self.result_info.setText(f"Didn't work: {msg}")
        self.status.showMessage(f"GIF section: {msg}", 8000)

    def _done(self, out: str) -> None:
        self.btn_make.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.show_result(out)
        self.status.showMessage(f"Saved {Path(out).name}", 6000)
        self._job_done.emit(out)

    def show_result(self, out: str) -> None:
        self.result = out
        for b in (self.btn_open, self.btn_folder, self.btn_again):
            b.setEnabled(True)
        if self._movie is not None:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None
        size = Path(out).stat().st_size if Path(out).exists() else 0
        info = f"{Path(out).name} · {_size(size)}"
        if Path(out).suffix.lower() in (".gif", ".webp"):
            if self.result_player is not None:
                self.result_player.stop()
                self.result_player.hide()
            self.result_view.show()
            m = QMovie(out)
            m.setCacheMode(QMovie.CacheAll)
            if m.isValid():
                m.jumpToFrame(0)
                fs = m.currentImage().size()
                box = QSize(max(200, self.result_view.width() - 8), max(150, self.result_view.height() - 8))
                if fs.width() > box.width() or fs.height() > box.height():
                    m.setScaledSize(fs.scaled(box, Qt.KeepAspectRatio))
                self.result_view.setMovie(m)
                m.start()
                self._movie = m
                info += f" · {fs.width()}×{fs.height()} · {m.frameCount()} frames"
            else:
                self.result_view.setText("Saved - this Qt can't preview it")
        else:
            self.result_view.clear()
            if self.result_player is not None:
                self.result_view.hide()
                self.result_player.show()
                self.result_player.load(out)
            else:
                self.result_view.setText("Saved - press Open to watch it")
        self.result_info.setText(info)

    def store_settings(self) -> None:
        self.s.set("gif_output", self.output())
        self.s.set("gif_fps", int(self.fps.currentData() or 0))
        self.s.set("gif_width", int(self.size_box.currentData() or 0))
        self.s.set("gif_quality", self.quality.currentData())
        self.s.set("gif_loop", self.loop.isChecked())
        self.s.set("gif_same_dir", self.same.isChecked())
        self.s.set("gif_out_dir", self.out.path())

    def shutdown(self) -> None:
        self.job.cancel()
        self.player.stop()
        if self.result_player is not None:
            self.result_player.stop()
        if self._movie is not None:
            self._movie.stop()
        try:
            self.store_settings()
        except RuntimeError:
            pass


def _size(n: int) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} bytes"
