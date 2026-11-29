"""TTS & Ambience tab."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSlider,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from swale.core.audio import DEFAULT_FORMAT, FORMATS, LOSSLESS, fill_format_combo, format_ext, short_label
from swale.platform import get_platform
from swale.platform.base import popen_flags
from swale.ui.widgets import Collapsible, FolderPicker, card, h1, muted, open_folder, primary

from . import beds, engine
from .voices import DEFAULT_VOICE, VOICES, voice_label

PREVIEW_FALLBACK = "Hello! This is a short preview of this voice. How does it sound?"
AUDIO_FILTER = "Audio files (*.mp3 *.wav *.flac *.ogg *.opus *.m4a *.aac);;All files (*)"
ROW_DEFAULT_VOICES = [DEFAULT_VOICE, "af_bella", "bf_emma", "af_nicole"]
SOUND_NONE = "none"
SOUND_FILE = "file"
PREVIEW_IDLE = "▶ Preview"
PREVIEW_STOP = "■ Stop preview"


class _Worker(QObject):
    progress = Signal(float, str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def run(self, fn) -> None:
        self.cancel.clear()

        def target():
            try:
                self.done.emit(str(fn(self.cancel, lambda p, t: self.progress.emit(float(p), t))))
            except engine.Cancelled:
                self.failed.emit("Cancelled")
            except Exception as e:  # noqa: BLE001
                self.failed.emit(f"{type(e).__name__}: {e}")
        self.thread = threading.Thread(target=target, daemon=True)
        self.thread.start()


class VoiceRow(QWidget):
    """One voice in the blend: dropdown + weight slider + normalized % label."""
    changed = Signal()

    def __init__(self, n: int, voice: str, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel(f"Voice {n}")
        self.label.setMinimumWidth(52)
        self.combo = QComboBox()
        for v in VOICES:
            self.combo.addItem(voice_label(v), v)
        i = self.combo.findData(voice)
        self.combo.setCurrentIndex(max(0, i))
        self.weight = QSlider(Qt.Horizontal)
        self.weight.setRange(1, 100)
        self.weight.setValue(50)
        self.weight.setToolTip("How much of this voice goes into the blend")
        self.pct = QLabel("100%")
        self.pct.setMinimumWidth(44)
        self.pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.label)
        lay.addWidget(self.combo, 2)
        lay.addWidget(self.weight, 1)
        lay.addWidget(self.pct)
        self.combo.currentIndexChanged.connect(lambda _i: self.changed.emit())
        self.weight.valueChanged.connect(lambda _v: self.changed.emit())

    def voice(self) -> str:
        return self.combo.currentData()

    def set_voice(self, v: str) -> None:
        i = self.combo.findData(v)
        if i >= 0:
            self.combo.setCurrentIndex(i)


class AmbienceRow(QWidget):
    """One ambience layer: sound dropdown, its settings, volume, solo Preview and Remove."""
    changed = Signal()
    remove_requested = Signal(object)
    preview_requested = Signal(object)

    def __init__(self, n: int, removable: bool, parent=None):
        super().__init__(parent)
        self.fade_in = 3.0              # set by the tab (one fade setting for the whole mix)
        self.fade_out = 4.0
        self._kind = "rain"
        self._source = "builtin"
        self.tone_values = {k: list(v) for k, v in beds.TONE_DEFAULTS.items()}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self.label = QLabel(f"Layer {n}")
        self.label.setMinimumWidth(56)
        self.sound = QComboBox()
        self.sound.addItem("None", SOUND_NONE)
        for k, label in beds.BEDS.items():
            self.sound.addItem(label, k)
        self.sound.addItem("Custom audio file…", SOUND_FILE)
        self.vol = QSlider(Qt.Horizontal)
        self.vol.setRange(-40, 0)
        self.vol.setValue(-18)
        self.vol.setToolTip("Volume of this layer under the voice")
        self.vol_lbl = QLabel("-18 dB")
        self.vol_lbl.setMinimumWidth(52)
        self.vol_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.btn_preview = QPushButton("▶")
        self.btn_preview.setToolTip("Preview this layer alone (about 10 seconds)")
        self.btn_preview.setFixedWidth(40)
        self.btn_remove = QPushButton("×")
        self.btn_remove.setToolTip("Remove this layer")
        self.btn_remove.setFixedWidth(34)
        self.btn_remove.setVisible(removable)      # layer 1 can be None, but never removed
        top.addWidget(self.label)
        top.addWidget(self.sound, 2)
        top.addWidget(self.vol, 1)
        top.addWidget(self.vol_lbl)
        top.addWidget(self.btn_preview)
        top.addWidget(self.btn_remove)
        outer.addLayout(top)

        self.detail = QWidget()
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(60, 0, 0, 0)
        dl.setSpacing(2)
        self.tone_box = QWidget()
        tl = QHBoxLayout(self.tone_box)
        tl.setContentsMargins(0, 0, 0, 0)
        self.carrier = QDoubleSpinBox()
        self.carrier.setRange(*beds.CARRIER_RANGE)
        self.carrier.setDecimals(1)
        self.carrier.setSuffix(" Hz")
        self.beat = QDoubleSpinBox()
        self.beat.setRange(*beds.BEAT_RANGE)
        self.beat.setDecimals(2)
        self.beat.setSingleStep(0.5)
        self.beat.setSuffix(" Hz")
        self.beat_lbl = QLabel("Beat")
        self.match = QCheckBox("Match isochronic to binaural")
        self.match.setToolTip("Use the same carrier and pulse as the first Binaural beats layer, so the two "
                              "always agree (the pulse rate equals the binaural beat).")
        tl.addWidget(QLabel("Carrier"))
        tl.addWidget(self.carrier)
        tl.addSpacing(12)
        tl.addWidget(self.beat_lbl)
        tl.addWidget(self.beat)
        tl.addSpacing(12)
        tl.addWidget(self.match)
        tl.addStretch(1)
        dl.addWidget(self.tone_box)
        self.file_box = QWidget()
        fl = QHBoxLayout(self.file_box)
        fl.setContentsMargins(0, 0, 0, 0)
        self.file = QLineEdit()
        self.file.setPlaceholderText("Choose an audio file - it loops to fit the voice")
        self.btn_browse = QPushButton("Browse…")
        fl.addWidget(self.file, 1)
        fl.addWidget(self.btn_browse)
        dl.addWidget(self.file_box)
        self.desc = muted("")
        dl.addWidget(self.desc)
        outer.addWidget(self.detail)

        self.sound.currentIndexChanged.connect(self._sound_changed)
        self.vol.valueChanged.connect(self._vol_changed)
        self.carrier.valueChanged.connect(self._tone_edited)
        self.beat.valueChanged.connect(self._tone_edited)
        self.match.toggled.connect(lambda _on: self.changed.emit())
        self.file.textChanged.connect(lambda _t: self.changed.emit())
        self.btn_browse.clicked.connect(self._browse)
        self.btn_preview.clicked.connect(lambda: self.preview_requested.emit(self))
        self.btn_remove.clicked.connect(lambda: self.remove_requested.emit(self))
        self._binaural: tuple[float, float] | None = None
        self._refresh()

    # -- reading / writing the layer ------------------------------------------------
    def set_number(self, n: int, removable: bool) -> None:
        self.label.setText(f"Layer {n}")
        self.btn_remove.setVisible(removable)

    def layer(self) -> engine.Ambience:
        sound = self.sound.currentData()
        c, b = self.tone_values.get(self._kind, (self.carrier.value(), self.beat.value()))
        if sound in beds.TONE_KINDS and not self._is_matched():
            c, b = self.carrier.value(), self.beat.value()
        return engine.Ambience(path=self.file.text().strip(), volume_db=float(self.vol.value()),
                               fade_in=self.fade_in, fade_out=self.fade_out, source=self._source,
                               kind=self._kind, carrier=float(c), beat=float(b), on=sound != SOUND_NONE,
                               match=self.match.isChecked())

    def set_layer(self, a: engine.Ambience) -> None:
        if a.kind in beds.TONE_KINDS:
            self.tone_values[a.kind] = [float(a.carrier), float(a.beat)]
        self._kind = a.kind if a.kind in beds.BEDS else self._kind
        self._source = a.source if a.source in ("builtin", "file") else self._source
        self.file.blockSignals(True)
        self.file.setText(a.path)
        self.file.blockSignals(False)
        self.vol.setValue(int(round(a.volume_db)))
        self.fade_in, self.fade_out = float(a.fade_in), float(a.fade_out)
        self.match.blockSignals(True)
        self.match.setChecked(bool(a.match))
        self.match.blockSignals(False)
        key = SOUND_NONE if not a.on else (SOUND_FILE if a.source == "file" else a.kind)
        self.sound.blockSignals(True)
        self.sound.setCurrentIndex(max(0, self.sound.findData(key)))
        self.sound.blockSignals(False)
        self._load_tone_spins()
        self._refresh()

    # -- internals ---------------------------------------------------------------------
    def _is_matched(self) -> bool:
        return (self.sound.currentData() == "isochronic" and self.match.isChecked()
                and self._binaural is not None)

    def _load_tone_spins(self) -> None:
        c, b = self.tone_values.get(self._kind, (200.0, 6.0))
        if self._is_matched():
            c, b = self._binaural
        for sp, v in ((self.carrier, c), (self.beat, b)):
            sp.blockSignals(True)
            sp.setValue(float(v))
            sp.blockSignals(False)

    def _sound_changed(self, *_):
        sound = self.sound.currentData()
        if sound == SOUND_FILE:
            self._source = "file"
        elif sound in beds.BEDS:
            self._source, self._kind = "builtin", sound
        self._load_tone_spins()
        self._refresh()
        self.changed.emit()

    def _vol_changed(self, v: int) -> None:
        self.vol_lbl.setText(f"{v} dB")
        self.changed.emit()

    def _tone_edited(self, *_):
        if not self._is_matched() and self._kind in self.tone_values:
            self.tone_values[self._kind] = [self.carrier.value(), self.beat.value()]
        self._refresh()
        self.changed.emit()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose ambience", str(Path.home()), AUDIO_FILTER)
        if path:
            self.file.setText(path)
            self.sound.setCurrentIndex(self.sound.findData(SOUND_FILE))

    def apply_binaural(self, binaural: tuple[float, float] | None) -> None:
        """The first Binaural beats layer's (carrier, beat), or None when there isn't one."""
        self._binaural = binaural
        self._load_tone_spins()
        self._refresh()

    def _refresh(self) -> None:
        sound = self.sound.currentData()
        tone = sound in beds.TONE_KINDS
        self.tone_box.setVisible(tone)
        self.file_box.setVisible(sound == SOUND_FILE)
        iso = sound == "isochronic"
        self.match.setVisible(iso)
        self.match.setEnabled(self._binaural is not None)
        if iso and self._binaural is None:
            self.match.setToolTip("Add a Binaural beats layer first - this layer then copies its carrier and pulse.")
        matched = self._is_matched()
        self.carrier.setEnabled(not matched)
        self.beat.setEnabled(not matched)
        self.beat_lbl.setText("Pulse" if iso else "Beat")
        if tone:
            self.desc.setText(beds.describe(sound, self.carrier.value(), self.beat.value())
                              + (" Matched to the binaural layer." if matched else ""))
        elif sound == SOUND_FILE:
            self.desc.setText("Your own audio, looped to fit the voice.")
        elif sound == SOUND_NONE:
            self.desc.setText("No sound in this layer.")
        else:
            self.desc.setText(beds.describe(sound))
        self.detail.setVisible(True)
        for w in (self.vol, self.vol_lbl, self.btn_preview):
            w.setEnabled(sound != SOUND_NONE)


class TTSWidget(QWidget):
    title = "TTS & Ambience"

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.s = ctx.settings
        self.presets = engine.load_presets()
        self.worker = _Worker()
        self.previewer = _Worker()
        self.last_output = ""
        self._preview_proc: subprocess.Popen | None = None
        self._preview_owner: QPushButton | None = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(200)
        self._preview_timer.timeout.connect(self._check_preview)
        self.layer_rows: list[AmbienceRow] = []
        self._build()
        self._wire()
        self._load_settings()
        try:          # the wheel scrolls the page unless a dropdown / slider was clicked into
            from swale.ui.wheel import install as _wheel_install
        except ImportError:             # Swale 0.5.x
            from ._wheel import install as _wheel_install
        _wheel_install()

    # ---- UI -----------------------------------------------------------------
    def _build(self) -> None:
        self._make_controls()
        import importlib
        try:                            # Swale 0.6+: the app's cards (drag, resize, remembered layout)
            _cards = importlib.import_module("swale.ui.cards")
        except ImportError:             # Swale 0.5.x: the earlier single-column forms
            _cards = None
        if _cards is not None:
            self._layout_cards(_cards)
        else:
            self._layout_legacy()
        self.add_layer(engine.Ambience(source="builtin", kind="rain", on=False), sync=False)

    def _make_controls(self) -> None:
        """Every control of the tab; _layout_cards / _layout_legacy only place them."""
        # One Start / Stop button for the Kokoro engine (loads the voice model into memory).
        from swale.ui.engine_toggle import EngineToggle
        self.engine_toggle = EngineToggle("TTS engine (Kokoro)", start=engine.KokoroEngine.get,
                                          stop=engine.KokoroEngine.unload, is_running=engine.KokoroEngine.loaded,
                                          status=engine.KokoroEngine.status_text)
        self.engine_toggle.setToolTip("Loads the Kokoro voice model into memory (about 0.5-1 GB) or frees it "
                                      "again. Make audio starts it by itself when needed; closing Swale "
                                      "always stops it.")
        # Script
        self.script = QPlainTextEdit()
        self.script.setPlaceholderText("Type your script here.\n\nLeave a blank line between paragraphs for a "
                                       "natural pause. Add [pause 2] or [pause 1.5s] for exact pauses.")
        self.script.setMinimumHeight(180)
        self.btn_load = QPushButton("Load .txt…")
        self.btn_save = QPushButton("Save .txt…")
        self.btn_export = QPushButton("Export Cleaned .txt…")
        self.btn_export.setToolTip("Apply your pronunciation rules to the script and save the result as a "
                                   ".txt file you can use in any TTS app.")
        self._loaded_path = ""
        self.para_pause = QDoubleSpinBox()
        self.para_pause.setRange(0, 10)
        self.para_pause.setSingleStep(0.1)
        self.para_pause.setSuffix(" s")
        self.chars = QLabel("0 characters")
        self.chars.setObjectName("muted")
        # Voice
        self.preset = QComboBox()
        self.preset.setMinimumWidth(200)
        self.btn_preset_save = QPushButton("Save preset…")
        self.btn_preset_del = QPushButton("Delete")
        self.voice_count = QComboBox()
        for n in range(1, engine.MAX_VOICES + 1):
            self.voice_count.addItem("1 voice" if n == 1 else f"{n} voices (blend)", n)
        self.btn_preview = QPushButton(PREVIEW_IDLE)
        self.btn_preview.setToolTip("Preview the whole voice mix")
        self.solo_box = QWidget()
        sl = QHBoxLayout(self.solo_box)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(4)
        solo_lbl = QLabel("Solo")
        solo_lbl.setObjectName("muted")
        sl.addWidget(solo_lbl)
        self.solo_btns: list[QPushButton] = []
        for i in range(engine.MAX_VOICES):
            b = QPushButton(f"▶ {i + 1}")
            b.setToolTip(f"Preview voice {i + 1} on its own")
            b.setMinimumWidth(48)
            self.solo_btns.append(b)
            sl.addWidget(b)
        self.voice_rows: list[VoiceRow] = [VoiceRow(i + 1, ROW_DEFAULT_VOICES[i]) for i in range(engine.MAX_VOICES)]
        self.voice = self.voice_rows[0].combo        # compatibility alias
        self.speed = QSlider(Qt.Horizontal)
        self.speed.setRange(50, 200)
        self.speed.setValue(100)
        self.speed_lbl = QLabel("1.00×")
        self.speed_lbl.setMinimumWidth(50)
        # Pronunciations
        self.pron_help = muted("Words the voice gets wrong: write how they should sound. Click a cell to edit, "
                               "Tab moves between Word and Spoken as. Matches whole words, ignoring upper/lower case.")
        self.pron_help.setWordWrap(True)
        self.pron = QTableWidget(0, 2)
        self.pron.setHorizontalHeaderLabels(["Word", "Spoken as"])
        self.pron.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.pron.verticalHeader().setVisible(False)
        self.pron.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.pron.setEditTriggers(QAbstractItemView.AllEditTriggers)
        self.pron.setTabKeyNavigation(True)
        self.pron.setMinimumHeight(130)
        self.btn_pron_add = QPushButton("Add word")
        self.btn_pron_del = QPushButton("Remove")
        self.pron_section = None
        # Ambience (any number of layers; layer 1 can be None but is never removed)
        self.amb_help = muted("Stack as many layers as you like: rain, noise, tones or your own audio. Each layer "
                              "has its own volume and a solo preview.")
        self.amb_help.setWordWrap(True)
        self.layers_box = QVBoxLayout()
        self.layers_box.setContentsMargins(0, 0, 0, 0)
        self.layers_box.setSpacing(8)
        self.btn_add_layer = QPushButton("+ Add layer")
        self.fade_in = QDoubleSpinBox()
        self.fade_out = QDoubleSpinBox()
        for sp in (self.fade_in, self.fade_out):
            sp.setRange(0, 30)
            sp.setSingleStep(0.5)
            sp.setSuffix(" s")
        # Output
        self.fmt = QComboBox()
        fill_format_combo(self.fmt, DEFAULT_FORMAT)
        self.fmt_hint = muted("")
        self.out_dir = FolderPicker(self.s.get("tts_out_dir", ""))
        self.out_name = QLineEdit()
        self.out_name.setPlaceholderText("File name (optional - made from the first words)")
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)          # only shown while working
        self.state = muted("Ready")
        self.btn_make = primary("Make audio")
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_play = QPushButton("▶ Play")
        self.btn_play.setEnabled(False)
        self.btn_open = QPushButton("Open folder")

    @staticmethod
    def _row(*items, stretch_at: int | None = None) -> QHBoxLayout:
        """A row of widgets; ints are spacing, None is a stretch."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        for it in items:
            if it is None:
                row.addStretch(1)
            elif isinstance(it, int):
                row.addSpacing(it)
            elif isinstance(it, tuple):
                row.addWidget(it[0], it[1])
            else:
                row.addWidget(it)
        return row

    def _layout_cards(self, C) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        self.header = C.TabHeader("TTS & Ambience", "Write or load a script, pick a voice, press Make audio. "
                                  "Everything runs offline.")
        root.addWidget(self.header)
        ec = C.Card("tts-engine")
        ec.add(self.engine_toggle)
        root.addWidget(ec)
        self.area = C.CardArea("tts", self.s)
        self.header.add_area(self.area)
        root.addWidget(self.area, 1)

        # Script (takes the spare height of its column)
        sc = C.Card("tts-script", "Script", grow=True)
        sc.add(self.script, 1)
        files = C.FlowLayout()
        for b in (self.btn_load, self.btn_export, self.btn_save):
            files.addWidget(b)
        sc.add_layout(files)
        prow = self._row(self.para_pause, None, self.chars)
        sc.add(C.Field("Paragraph pause", prow, "Silence added at each blank line between paragraphs."))

        # Voice
        vc = C.Card("tts-voice", "Voice")
        vc.add(C.Field("Preset", self._row((self.preset, 1), self.btn_preset_save, self.btn_preset_del),
                       max_width=None))
        vc.add(C.Field("Voices", self._row(self.voice_count, self.btn_preview, 10, self.solo_box, None),
                       "Two or more voices are blended into one; the sliders set how much of each.", max_width=None))
        for r in self.voice_rows:
            vc.add(r)
        vc.add(C.Field("Speed", self._row((self.speed, 1), self.speed_lbl)))

        # Pronunciations
        pc = C.Card("tts-pron", "Pronunciations")
        pc.add(self.pron_help)
        pc.add(self.pron, 1)
        pc.add_layout(self._row(self.btn_pron_add, self.btn_pron_del, None))

        # Ambience
        ac = C.Card("tts-ambience", "Background ambience")
        ac.add(self.amb_help)
        ac.add_layout(self.layers_box)
        ac.add_layout(self._row(self.btn_add_layer, None))
        ac.add(C.Field("Fade in / out", self._row(self.fade_in, 8, QLabel("out"), self.fade_out, None),
                       "Fades the ambience at the start and the end of the track."))

        # Output
        oc = C.Card("tts-output", "Output")
        oc.add(C.Field("Save as", self._row((self.fmt, 1), (self.fmt_hint, 2)), max_width=None))
        oc.add(C.Field("Folder", self.out_dir, max_width=None))
        oc.add(C.Field("File name", self.out_name))
        oc.add(self.bar)
        oc.add(self.state)
        brow = C.FlowLayout()
        for b in (self.btn_make, self.btn_cancel):
            brow.addWidget(b)
        brow.addStretch()
        for b in (self.btn_play, self.btn_open):
            brow.addWidget(b)
        oc.add_layout(brow)

        self.cards_by_id = {}
        for card, col, order in ((sc, 0, 10), (vc, 1, 20), (pc, 0, 30), (ac, 1, 40), (oc, 1, 50)):
            self.cards_by_id[card.card_id] = card
            self.area.add_card(card, col, order)

    def _layout_legacy(self) -> None:
        """Swale 0.5.x: one column of plain cards with side labels (as in TTS 0.5.1)."""
        self.header = None
        self.area = None
        self.cards_by_id = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        root.addWidget(h1("TTS & Ambience"))
        root.addWidget(muted("Write or load a script, pick a voice, press Make audio. Everything runs offline."))
        root.addWidget(self.engine_toggle)

        c, cl = card()
        cl.addWidget(self.script, 1)
        cl.addLayout(self._row(self.btn_load, self.btn_export, self.btn_save, 12, QLabel("Paragraph pause"),
                               self.para_pause, None, self.chars))
        root.addWidget(c, 1)

        vc, vl = card()
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        form.addRow("Preset", self._row((self.preset, 1), self.btn_preset_save, self.btn_preset_del))
        form.addRow("Voices", self._row(self.voice_count, self.btn_preview, 10, self.solo_box, None))
        vl.addLayout(form)
        for r in self.voice_rows:
            vl.addWidget(r)
        form2 = QFormLayout()
        form2.setLabelAlignment(Qt.AlignRight)
        form2.addRow("Speed", self._row((self.speed, 1), self.speed_lbl))
        vl.addLayout(form2)
        pw = QWidget()
        pl = QVBoxLayout(pw)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.pron_help)
        pl.addWidget(self.pron)
        pl.addLayout(self._row(self.btn_pron_add, self.btn_pron_del, None))
        self.pron_section = Collapsible("Pronunciations", pw, False)
        vl.addWidget(self.pron_section)
        root.addWidget(vc)

        ac, al = card()
        al.addWidget(QLabel("<b>Background ambience</b>"))
        al.addWidget(self.amb_help)
        al.addLayout(self.layers_box)
        al.addLayout(self._row(self.btn_add_layer, 16, QLabel("Fade in"), self.fade_in, 8, QLabel("out"),
                               self.fade_out, None))
        root.addWidget(ac)

        oc, ol = card()
        of = QFormLayout()
        of.setLabelAlignment(Qt.AlignRight)
        of.addRow("Save as", self._row((self.fmt, 1), (self.fmt_hint, 2)))
        of.addRow("Folder", self.out_dir)
        of.addRow("File name", self.out_name)
        ol.addLayout(of)
        ol.addWidget(self.bar)
        ol.addWidget(self.state)
        ol.addLayout(self._row(self.btn_make, self.btn_cancel, None, self.btn_play, self.btn_open))
        root.addWidget(oc)

    def _wire(self) -> None:
        self.script.textChanged.connect(lambda: self.chars.setText(f"{len(self.script.toPlainText())} characters"))
        self.btn_load.clicked.connect(lambda: self.load_txt())
        self.btn_save.clicked.connect(lambda: self.save_txt())
        self.btn_export.clicked.connect(lambda: self.export_cleaned_txt())
        self.voice_count.currentIndexChanged.connect(lambda _i: self._update_voice_rows())
        for r in self.voice_rows:
            r.changed.connect(self._update_percents)
        self.speed.valueChanged.connect(lambda v: self.speed_lbl.setText(f"{v / 100:.2f}×"))
        self.btn_add_layer.clicked.connect(lambda: self.add_layer())
        self.fade_in.valueChanged.connect(lambda _v: self._apply_fades())
        self.fade_out.valueChanged.connect(lambda _v: self._apply_fades())
        self.fmt.currentIndexChanged.connect(lambda _i: self._update_fmt_hint())
        for i, b in enumerate(self.solo_btns):
            b.clicked.connect(lambda _c=False, n=i + 1: self._toggle_preview(self.solo_btns[n - 1],
                                                                              lambda: self.preview_voice(n)))
        self.btn_pron_add.clicked.connect(self.add_pron_row)
        self.btn_pron_del.clicked.connect(self._del_pron_rows)
        self.pron.itemChanged.connect(lambda _i: self.save_pronunciations())
        self.pron.clicked.connect(self._clicked_cell)
        self.preset.activated.connect(lambda _i: self.apply_preset(self.preset.currentData()))
        self.btn_preset_save.clicked.connect(self._save_preset_dialog)
        self.btn_preset_del.clicked.connect(self._delete_preset)
        self.btn_preview.clicked.connect(lambda: self._preview_clicked())
        self.btn_make.clicked.connect(self.make)
        self.btn_cancel.clicked.connect(lambda: self.worker.cancel.set())
        self.btn_play.clicked.connect(self.play)
        self.btn_open.clicked.connect(lambda: open_folder(self.out_dir.path()))
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        self.previewer.done.connect(self._play_preview)
        self.previewer.failed.connect(self._preview_failed)

    # ---- voices ---------------------------------------------------------------
    def active_rows(self) -> list[VoiceRow]:
        return self.voice_rows[:int(self.voice_count.currentData() or 1)]

    def _update_voice_rows(self) -> None:
        n = int(self.voice_count.currentData() or 1)
        for i, r in enumerate(self.voice_rows):
            r.setVisible(i < n)
            r.weight.setEnabled(n > 1)
        self.solo_box.setVisible(n > 1)
        for i, b in enumerate(self.solo_btns):
            b.setVisible(i < n)
        self._update_percents()

    def _update_percents(self) -> None:
        rows = self.active_rows()
        pcts = engine.percent_labels([r.weight.value() for r in rows]) if len(rows) > 1 else [100]
        for r, p in zip(rows, pcts):
            r.pct.setText(f"{p}%")

    def voice_mix(self) -> list[tuple[str, float]]:
        rows = self.active_rows()
        if len(rows) == 1:
            return [(rows[0].voice(), 1.0)]
        return engine.normalize_mix([(r.voice(), r.weight.value()) for r in rows])

    def set_voice_mix(self, mix) -> None:
        rows = engine.normalize_mix(mix)
        self.voice_count.setCurrentIndex(max(0, self.voice_count.findData(len(rows))))
        for r, (v, w) in zip(self.voice_rows, rows):
            r.set_voice(v)
            r.weight.setValue(max(1, min(100, round(w * 100))))
        self._update_voice_rows()

    # ---- ambience layers ----------------------------------------------------------
    def add_layer(self, a: engine.Ambience | None = None, sync: bool = True) -> AmbienceRow:
        """Add a layer (any number). The first one can be None but can't be removed."""
        n = len(self.layer_rows) + 1
        row = AmbienceRow(n, removable=n > 1)
        row.fade_in, row.fade_out = self.fade_in.value() if hasattr(self, "fade_in") else 3.0, \
            self.fade_out.value() if hasattr(self, "fade_out") else 4.0
        row.set_layer(a or engine.Ambience(source="builtin", kind="pink", on=True,
                                           volume_db=-24.0 if n > 1 else -18.0))
        row.changed.connect(self._layers_changed)
        row.remove_requested.connect(self.remove_layer)
        row.preview_requested.connect(lambda r: self._toggle_preview(r.btn_preview,
                                                                     lambda: self.preview_layer(r)))
        self.layer_rows.append(row)
        self.layers_box.addWidget(row)
        if sync:
            self._layers_changed()
        return row

    def remove_layer(self, row: AmbienceRow) -> bool:
        if row not in self.layer_rows or self.layer_rows.index(row) == 0:
            return False
        self.layer_rows.remove(row)
        self.layers_box.removeWidget(row)
        row.setParent(None)
        row.deleteLater()
        self._layers_changed()
        return True

    def set_layers(self, layers: list[engine.Ambience]) -> None:
        layers = list(layers) or [engine.Ambience(source="builtin", kind="rain", on=False)]
        while len(self.layer_rows) > 1:
            self.remove_layer(self.layer_rows[-1])
        self.fade_in.blockSignals(True)
        self.fade_out.blockSignals(True)
        self.fade_in.setValue(float(layers[0].fade_in))
        self.fade_out.setValue(float(layers[0].fade_out))
        self.fade_in.blockSignals(False)
        self.fade_out.blockSignals(False)
        self.layer_rows[0].fade_in, self.layer_rows[0].fade_out = self.fade_in.value(), self.fade_out.value()
        self.layer_rows[0].set_layer(layers[0])
        for a in layers[1:]:
            self.add_layer(a, sync=False)
        self._layers_changed()

    def _apply_fades(self) -> None:
        for r in self.layer_rows:
            r.fade_in, r.fade_out = self.fade_in.value(), self.fade_out.value()

    def _layers_changed(self, *_):
        for i, r in enumerate(self.layer_rows):
            r.set_number(i + 1, removable=i > 0)
        self._apply_fades()
        self._sync_binaural()

    def _sync_binaural(self) -> None:
        """'Match isochronic to binaural': matched isochronic layers follow the first Binaural layer."""
        bin_ = None
        for r in self.layer_rows:
            a = r.layer()
            if a.active and a.is_builtin and a.kind == "binaural":
                bin_ = (a.carrier, a.beat)
                break
        for r in self.layer_rows:
            r.apply_binaural(bin_)

    def ambience_layers(self) -> list[engine.Ambience]:
        """Every layer as shown (including layers set to None)."""
        return [r.layer() for r in self.layer_rows]

    def active_layers(self) -> list[engine.Ambience]:
        """Layers that make sound, with 'Match isochronic to binaural' applied."""
        return engine.resolve_layers(self.ambience_layers())

    # 0.3-style single-ambience helpers (layer 1)
    def ambience_settings(self) -> engine.Ambience:
        return self.layer_rows[0].layer()

    def set_ambience_settings(self, a: engine.Ambience, on: bool | None = None) -> None:
        if on is not None:
            a = engine.Ambience(**{**a.to_dict(), "on": bool(on)})
        self.fade_in.setValue(float(a.fade_in))
        self.fade_out.setValue(float(a.fade_out))
        self.layer_rows[0].set_layer(a)
        self._layers_changed()

    def ambience(self) -> engine.Ambience | None:
        act = self.active_layers()
        return act[0] if act else None

    # ---- settings -------------------------------------------------------------
    def _load_settings(self) -> None:
        s = self.s
        self.para_pause.setValue(float(s.get("tts_paragraph_pause", 0.8)))
        mix = s.get("tts_voices", None)
        if not mix:   # settings from 0.2: one voice + optional blend partner
            v1 = s.get("tts_voice", DEFAULT_VOICE) or DEFAULT_VOICE
            v2 = s.get("tts_voice2", "")
            b = float(s.get("tts_blend", 0.5))
            mix = [(v1, b), (v2, 1 - b)] if v2 else [(v1, 1.0)]
        self.set_voice_mix(mix)
        self.speed.setValue(int(float(s.get("tts_speed", 1.0)) * 100))
        saved = s.get("tts_layers", None)
        layers = [x for x in (engine.Ambience.from_dict(d) for d in saved) if x] \
            if isinstance(saved, list) and saved else []
        if not layers:      # settings from 0.3 and earlier: a single ambience
            old_file = s.get("tts_amb_file", "")
            src = s.get("tts_amb_source", "file" if old_file else "builtin")
            kind = s.get("tts_amb_kind", "rain")
            tones = {k: s.get(f"tts_tone_{k}", None) for k in beds.TONE_KINDS}
            c, b = beds.TONE_DEFAULTS.get(kind, (200.0, 6.0))
            if isinstance(tones.get(kind), (list, tuple)) and len(tones[kind]) == 2:
                c, b = float(tones[kind][0]), float(tones[kind][1])
            layers = [engine.Ambience(old_file, float(s.get("tts_amb_db", -18)), float(s.get("tts_fade_in", 3.0)),
                                      float(s.get("tts_fade_out", 4.0)), src, kind, c, b,
                                      on=bool(s.get("tts_amb_on", False)))]
        self.set_layers(layers)
        fill_format_combo(self.fmt, s.get("tts_format", DEFAULT_FORMAT))
        self._update_fmt_hint()
        self.script.setPlainText(s.get("tts_script", ""))
        for w, sp in engine.load_pronunciations():
            self._add_pron_row(w, sp, save=False, edit=False)
        self._refresh_presets()

    def store_settings(self) -> None:
        p = self.current_preset()
        s = self.s
        s.set("tts_paragraph_pause", p.paragraph_pause)
        s.set("tts_voices", [[v, w] for v, w in p.mix()])
        s.set("tts_voice", p.voice)          # 0.2-compatible keys
        s.set("tts_voice2", p.voice2)
        s.set("tts_blend", p.blend)
        s.set("tts_speed", p.speed)
        layers = self.ambience_layers()
        a = layers[0]
        s.set("tts_layers", [l.to_dict() for l in layers])
        s.set("tts_amb_on", a.on)                       # 0.3-compatible keys (layer 1)
        s.set("tts_amb_source", a.source)
        s.set("tts_amb_kind", a.kind)
        s.set("tts_amb_file", a.path)
        s.set("tts_amb_db", a.volume_db)
        s.set("tts_fade_in", a.fade_in)
        s.set("tts_fade_out", a.fade_out)
        for k, vals in self.layer_rows[0].tone_values.items():
            s.set(f"tts_tone_{k}", list(vals))
        s.set("tts_format", self.fmt.currentData())
        s.set("tts_out_dir", self.out_dir.path())
        s.set("tts_script", self.script.toPlainText()[:200_000])

    @staticmethod
    def _select(cb: QComboBox, data) -> None:
        i = cb.findData(data)
        if i >= 0:
            cb.setCurrentIndex(i)

    # ---- script files -----------------------------------------------------------
    def load_txt(self, path: str | None = None) -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Load script", str(Path.home()),
                                                  "Text files (*.txt *.md);;All files (*)")
        if path:
            self.script.setPlainText(Path(path).read_text(encoding="utf-8-sig", errors="replace"))
            self._loaded_path = str(path)
            if not self.out_name.text():
                self.out_name.setText(Path(path).stem)

    def save_txt(self, path: str | None = None) -> None:
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Save script", str(Path.home() / "script.txt"),
                                                  "Text files (*.txt)")
        if path:
            Path(path).write_text(self.script.toPlainText(), encoding="utf-8")

    def default_export_path(self) -> Path:
        name = engine.cleaned_txt_name(self._loaded_path or None)
        if self._loaded_path:
            folder = Path(self._loaded_path).parent
        else:
            folder = Path(self.out_dir.path() or str(Path.home())).expanduser()
        return folder / name

    def export_cleaned_txt(self, path: str | None = None) -> int | None:
        """Apply the pronunciation rules to the script and save it as UTF-8 .txt."""
        text = self.script.toPlainText()
        if not text.strip():
            self.state.setText("Write or load a script first.")
            return None
        if not path:
            path, _ = QFileDialog.getSaveFileName(self, "Export cleaned script", str(self.default_export_path()),
                                                  "Text files (*.txt)")
        if not path:
            return None
        if not Path(path).suffix:
            path += ".txt"
        try:
            n = engine.export_cleaned_txt(text, self.pronunciation_rows(), path)
        except OSError as e:
            self.state.setText(f"⚠ Couldn't save: {e}")
            return None
        msg = f"Exported {Path(path).name} - {n} replacement{'' if n == 1 else 's'} made"
        self.state.setText(msg)
        log = getattr(self.ctx, "log", None)
        if callable(log):
            log(msg)
        return n

    # ---- pronunciations -----------------------------------------------------------
    def _cell(self, r: int, c: int) -> str:
        it = self.pron.item(r, c)
        return it.text() if it else ""

    def _row_empty(self, r: int) -> bool:
        return not self._cell(r, 0).strip() and not self._cell(r, 1).strip()

    def _blank_word_row(self) -> int:
        for r in range(self.pron.rowCount()):
            if not self._cell(r, 0).strip():
                return r
        return -1

    def add_pron_row(self) -> int:
        """Add word: reuse a row whose Word is still empty instead of piling up blank rows."""
        if self.pron_section is not None:
            self.pron_section.set_open(True)
        r = self._blank_word_row()
        if r < 0:
            r = self._add_pron_row("", "", save=False, edit=False)
        self.pron.setFocus()
        self._edit_cell(r, 0)
        return r

    def _edit_cell(self, r: int, c: int) -> None:
        """Make (r, c) current and open its editor (AllEditTriggers may already have opened it)."""
        if self.pron.currentRow() != r or self.pron.currentColumn() != c:
            self.pron.setCurrentCell(r, c)
        if self.pron.state() != QAbstractItemView.EditingState:
            self.pron.editItem(self.pron.item(r, c))

    def _clicked_cell(self, index) -> None:
        # One click always edits - even on the cell that is already current.
        if self.pron.state() != QAbstractItemView.EditingState:
            self.pron.edit(index)

    def _add_pron_row(self, word: str, spoken: str, save: bool = True, edit: bool = True) -> int:
        self.pron.blockSignals(True)
        r = self.pron.rowCount()
        self.pron.insertRow(r)
        self.pron.setItem(r, 0, QTableWidgetItem(word))
        self.pron.setItem(r, 1, QTableWidgetItem(spoken))
        self.pron.blockSignals(False)
        if not word and edit:
            self._edit_cell(r, 0)
        if save:
            self.save_pronunciations()
        return r

    def _del_pron_rows(self) -> None:
        for r in sorted({i.row() for i in self.pron.selectedIndexes()}, reverse=True):
            self.pron.removeRow(r)
        self.save_pronunciations()

    def prune_empty_rows(self, keep_current: bool = True) -> int:
        """Drop rows with nothing in them (except the one being typed into)."""
        cur = self.pron.currentRow() if keep_current else -1
        removed = 0
        self.pron.blockSignals(True)
        for r in range(self.pron.rowCount() - 1, -1, -1):
            if r != cur and self._row_empty(r):
                self.pron.removeRow(r)
                removed += 1
        self.pron.blockSignals(False)
        return removed

    def pronunciation_rows(self) -> list[tuple[str, str]]:
        rows = []
        for r in range(self.pron.rowCount()):
            w, s = self._cell(r, 0), self._cell(r, 1)
            if w.strip():
                rows.append((w.strip(), s))
        return rows

    def save_pronunciations(self) -> None:
        self.prune_empty_rows(keep_current=True)
        engine.save_pronunciations(self.pronunciation_rows())

    # ---- presets ---------------------------------------------------------------------
    def current_preset(self) -> engine.VoicePreset:
        return engine.VoicePreset.from_mix(self.voice_mix(), speed=self.speed.value() / 100,
                                           paragraph_pause=self.para_pause.value(),
                                           ambience=self.ambience_settings().to_dict(),
                                           layers=self.ambience_layers())

    def apply_preset(self, name: str | None) -> None:
        p = self.presets.get(name or "")
        if not p:
            return
        self.set_voice_mix(p.mix())
        self.speed.setValue(int(round(p.speed * 100)))
        self.para_pause.setValue(p.paragraph_pause)
        layers = p.ambience_layers()      # older presets: their single ambience becomes layer 1
        if layers:
            self.set_layers(layers)

    def _refresh_presets(self, select: str = "") -> None:
        self.preset.clear()
        self.preset.addItem("— choose a preset —", "")
        for n in sorted(self.presets, key=str.lower):
            self.preset.addItem(n, n)
        if select:
            self._select(self.preset, select)

    def save_preset(self, name: str) -> None:
        name = name.strip()
        if not name:
            return
        self.presets[name] = self.current_preset()
        engine.save_presets(self.presets)
        self._refresh_presets(name)

    def delete_preset(self, name: str) -> None:
        if self.presets.pop(name, None) is not None:
            engine.save_presets(self.presets)
        self._refresh_presets()

    def _save_preset_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "Save voice preset", "Preset name:",
                                        text=self.preset.currentData() or "")
        if ok:
            self.save_preset(name)

    def _delete_preset(self) -> None:
        if self.preset.currentData():
            self.delete_preset(self.preset.currentData())

    # ---- actions -------------------------------------------------------------------
    def output_path(self) -> Path:
        fmt = self.fmt.currentData()
        name = self.out_name.text().strip()
        name = f"{Path(name).stem}.{format_ext(fmt)}" if name else engine.default_out_name(
            self.script.toPlainText(), fmt)
        folder = Path(self.out_dir.path() or ".").expanduser()
        p = folder / name
        n = 2
        while p.exists():
            p = folder / f"{Path(name).stem} ({n}).{format_ext(fmt)}"
            n += 1
        return p

    def make_job(self) -> engine.TTSJob:
        return engine.TTSJob(text=self.script.toPlainText(), out_path=str(self.output_path()),
                             preset=self.current_preset(), fmt=self.fmt.currentData(),
                             layers=self.active_layers(), pronunciations=self.pronunciation_rows())

    def _busy(self, on: bool) -> None:
        self.bar.setVisible(on)
        if on:
            self.bar.setValue(0)

    def make(self) -> None:
        if not self.script.toPlainText().strip():
            self.state.setText("Write or load a script first.")
            return
        if self.engine_toggle.busy:
            self.state.setText("Wait until the TTS engine has finished starting / stopping.")
            return
        for amb in self.active_layers():
            if not amb.is_builtin and not Path(amb.path).exists():
                QMessageBox.warning(self, "TTS & Ambience", f"The ambience file can't be found:\n{amb.path}")
                return
        self.store_settings()
        job = self.make_job()
        self.btn_make.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self._busy(True)
        self.worker.run(lambda cancel, prog: engine.render(job, prog, cancel))

    def _on_progress(self, pct: float, text: str) -> None:
        self.bar.setValue(int(pct * 10))
        self.state.setText(text)

    def _on_done(self, path: str) -> None:
        self.last_output = path
        self.engine_toggle.refresh()
        try:   # a finished render proves an add-on / Kokoro update works (its backup can go later)
            from swale.core.components import note_success
            note_success("runtime-tts", "addon-tts")
        except Exception:  # noqa: BLE001
            pass
        self.btn_make.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.btn_play.setEnabled(True)
        self._busy(False)
        self.state.setText(f"Saved {Path(path).name}")

    def _on_failed(self, msg: str) -> None:
        self.engine_toggle.refresh()
        self.btn_make.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self._busy(False)
        self.state.setText(msg if msg == "Cancelled" else f"⚠ {msg}")

    def play(self) -> None:
        if self.last_output and Path(self.last_output).exists():
            get_platform().open_path(self.last_output)

    # ---- preview ---------------------------------------------------------------------
    @property
    def preview_playing(self) -> bool:
        return bool(self._preview_proc and self._preview_proc.poll() is None)

    def _preview_buttons(self) -> list[tuple[QPushButton, str, str]]:
        """(button, idle text, playing text) for every Preview button."""
        out = [(self.btn_preview, PREVIEW_IDLE, PREVIEW_STOP)]
        out += [(b, f"▶ {i + 1}", f"■ {i + 1}") for i, b in enumerate(self.solo_btns)]
        out += [(r.btn_preview, "▶", "■") for r in self.layer_rows]
        return out

    def _reset_preview_buttons(self) -> None:
        for b, idle, _stop in self._preview_buttons():
            b.setText(idle)
            b.setEnabled(True)
        self._preview_owner = None

    def _toggle_preview(self, owner: QPushButton, starter) -> None:
        if self.preview_playing and owner is self._preview_owner:
            self.stop_preview()
        else:
            starter()

    def _preview_clicked(self) -> None:
        self._toggle_preview(self.btn_preview, self.preview)

    def _begin_preview(self, owner: QPushButton) -> None:
        if self.preview_playing:
            self._preview_proc.terminate()  # type: ignore[union-attr]
            self._preview_timer.stop()
        for b, _i, _s in self._preview_buttons():
            b.setEnabled(False)
        self._preview_owner = owner
        self.state.setText("Making a short preview…")

    def _sample_text(self) -> str:
        text = self.script.toPlainText().strip()
        segs = [v for k, v in engine.parse_script(text) if k == "text"] if text else []
        return (segs[0] if segs else PREVIEW_FALLBACK)[:220]

    def _run_voice_preview(self, preset: engine.VoicePreset, owner: QPushButton) -> None:
        tmp = Path(tempfile.gettempdir()) / "swale-tts-preview.wav"
        job = engine.TTSJob(text=self._sample_text(), out_path=str(tmp), preset=preset, fmt="wav",
                            pronunciations=self.pronunciation_rows())
        self._begin_preview(owner)
        self.previewer.run(lambda cancel, prog: engine.render(job, None, cancel))

    def preview(self) -> None:
        """The whole voice mix."""
        self._run_voice_preview(self.current_preset(), self.btn_preview)

    def preview_voice(self, n: int) -> None:
        """Voice slot n (1-4) on its own, at the current speed."""
        row = self.voice_rows[n - 1]
        p = engine.VoicePreset.from_mix([(row.voice(), 1.0)], speed=self.speed.value() / 100,
                                        paragraph_pause=self.para_pause.value())
        self._run_voice_preview(p, self.solo_btns[n - 1])

    def preview_layer(self, row: AmbienceRow) -> None:
        """One ambience layer on its own (about 10 seconds, at its volume)."""
        layer = row.layer()
        if not engine.resolve_layers([layer]):
            self.state.setText("Choose a sound (or a file) for this layer first.")
            return
        if not layer.is_builtin and not Path(layer.path).exists():
            self.state.setText("That ambience file can't be found.")
            return
        tmp = Path(tempfile.gettempdir()) / "swale-tts-layer-preview.wav"
        self._begin_preview(row.btn_preview)
        self.previewer.run(lambda cancel, prog: engine.render_layer_preview(
            engine.resolve_layers([layer])[0], str(tmp)))

    def _update_fmt_hint(self) -> None:
        k = self.fmt.currentData()
        if k in FORMATS:
            self.fmt_hint.setText(f".{format_ext(k)} · {'lossless' if k in LOSSLESS else 'lossy'} · "
                                  f"{short_label(k)}")

    def _preview_failed(self, msg: str) -> None:
        self._reset_preview_buttons()
        self.state.setText("Preview failed: " + msg)

    def _preview_command(self, path: str) -> list[str] | None:
        ffplay = shutil.which("ffplay")
        return [ffplay, "-nodisp", "-autoexit", "-loglevel", "quiet", path] if ffplay else None

    def _play_preview(self, path: str) -> None:
        self.engine_toggle.refresh()
        owner = self._preview_owner or self.btn_preview
        self._reset_preview_buttons()
        if self.preview_playing:
            self._preview_proc.terminate()  # type: ignore[union-attr]
        cmd = self._preview_command(path)
        if not cmd:
            get_platform().open_path(path)
            self.state.setText("Preview opened in your audio player")
            return
        try:
            self._preview_proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                                  **popen_flags())
        except OSError as e:
            self._preview_failed(str(e))
            return
        self._preview_owner = owner
        for b, _idle, stop in self._preview_buttons():
            if b is owner:
                b.setText(stop)
        self.state.setText("Playing preview")
        self._preview_timer.start()

    def _check_preview(self) -> None:
        if self.preview_playing:
            return
        self._preview_timer.stop()
        self._preview_proc = None
        self._reset_preview_buttons()
        if self.state.text() == "Playing preview":
            self.state.setText("Preview finished")

    def stop_preview(self) -> None:
        if self.preview_playing:
            self._preview_proc.terminate()  # type: ignore[union-attr]
            try:
                self._preview_proc.wait(timeout=3)  # type: ignore[union-attr]
            except subprocess.TimeoutExpired:
                self._preview_proc.kill()  # type: ignore[union-attr]
        self._preview_timer.stop()
        self._preview_proc = None
        self._reset_preview_buttons()
        self.state.setText("Preview stopped")

    def shutdown(self) -> None:
        self.engine_toggle.shutdown()          # never leave Kokoro loaded
        self.prune_empty_rows(keep_current=False)
        self.save_pronunciations()
        self.store_settings()
        self.worker.cancel.set()
        if self.preview_playing:
            self._preview_proc.terminate()  # type: ignore[union-attr]
