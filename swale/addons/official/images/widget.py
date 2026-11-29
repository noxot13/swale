"""The AI Images tab (native Qt, Swale's look)."""
from __future__ import annotations

import copy
import json
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFrame,
                               QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

from swale.paths import config_dir, data_dir, user_folder
from swale.ui.widgets import Collapsible, FolderPicker, RawLog, card, h1, muted, open_folder

from . import config, generate, models, workflows as wf
from .engine import EngineError, ImageEngine

SAMPLERS = ["euler", "euler_ancestral", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_sde", "dpmpp_3m_sde", "er_sde",
            "uni_pc", "ddim", "lcm"]
SCHEDULERS = ["normal", "karras", "exponential", "sgm_uniform", "simple", "beta", "ddim_uniform"]
CLIP_TYPES = ["krea2", "flux", "stable_diffusion", "sd3", "qwen_image", "hidream", "lumina2", "wan", "chroma"]
DTYPES = ["default", "fp8_e4m3fn", "fp8_e4m3fn_fast", "fp8_e5m2"]
THUMB = 150
GALLERY_MAX = 300


def presets_path() -> Path:
    return config_dir() / "ai-images-presets.json"


def gallery_path() -> Path:
    return data_dir() / "ai-images-gallery.json"


def default_out_dir() -> str:
    try:
        pics = user_folder("pictures")
    except Exception:  # noqa: BLE001
        pics = Path.home() / "Pictures"
    return str(Path(pics) / "Swale AI Images")


def _read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(p)


class _Bridge(QObject):
    progress = Signal(float, str)
    image = Signal(object)                  # generate.Result
    done = Signal(int)
    failed = Signal(str, str)               # message, hint
    missing = Signal(object)                # list of missing files
    engine = Signal(str)                    # "starting" | "started" | "failed:<msg>"
    lists = Signal(object, object)          # object_info, folder_paths
    log = Signal(str)
    dl_progress = Signal(int, int)
    dl_done = Signal(str, str)              # path, error


def help_label(text: str) -> QLabel:
    l = muted(text)
    l.setStyleSheet("font-size: 9.5pt;")
    return l


class FileCombo(QComboBox):
    """A model-file dropdown that keeps the stored choice even while the lists aren't loaded, and marks a
    file ComfyUI doesn't have."""

    def __init__(self, none_label: str = "", parent=None):
        super().__init__(parent)
        self.none_label = none_label
        self.setMinimumWidth(320)
        self.setMaxVisibleItems(25)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(28)

    def fill(self, options: list[str] | None, current: str, labels=None) -> None:
        self.blockSignals(True)
        self.clear()
        if self.none_label:
            self.addItem(self.none_label, "")
        opts = list(options or [])
        for o in opts:
            self.addItem(labels(o) if labels else o, o)
        if current and current not in opts:
            text = current if options is None else f"⚠ {wf.strip_prefix(current)} (not found)"
            self.addItem(text, current)
        i = self.findData(current)
        self.setCurrentIndex(i if i >= 0 else 0)
        self.blockSignals(False)

    def value(self) -> str:
        return self.currentData() or ""


class LoraRow(QWidget):
    changed = Signal()

    def __init__(self, n: int, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.on = QCheckBox(f"LoRA {n}")
        self.name = FileCombo("(choose a LoRA)")
        self.strength = QDoubleSpinBox()
        self.strength.setRange(-4.0, 4.0)
        self.strength.setSingleStep(0.05)
        self.strength.setDecimals(2)
        self.strength.setValue(1.0)
        self.strength.setPrefix("strength ")
        self.strength.setToolTip("How strongly the LoRA changes the picture. 1.0 = as made; 0.6-0.8 is gentler.")
        lay.addWidget(self.on)
        lay.addWidget(self.name, 1)
        lay.addWidget(self.strength)
        self.on.toggled.connect(self.changed)
        self.name.currentIndexChanged.connect(self._picked)
        self.strength.valueChanged.connect(self.changed)

    def _picked(self, *_):
        if self.name.value() and not self.on.isChecked():
            self.on.setChecked(True)
        self.changed.emit()

    def set(self, d: dict, options) -> None:
        self.on.blockSignals(True)
        self.strength.blockSignals(True)
        self.on.setChecked(bool(d.get("on")))
        self.strength.setValue(float(d.get("strength", 1.0)))
        self.name.fill(options, d.get("name", ""))
        self.on.blockSignals(False)
        self.strength.blockSignals(False)

    def get(self) -> dict:
        return {"on": self.on.isChecked() and bool(self.name.value()), "name": self.name.value(),
                "strength": round(self.strength.value(), 3)}


class _FitStack(QWidget):
    """Like QStackedWidget, but only as tall as the page on show (hidden pages take no space)."""
    currentChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._pages: list[QWidget] = []
        self._cur = -1

    def addWidget(self, w: QWidget) -> int:
        self._pages.append(w)
        self._lay.addWidget(w)
        if self._cur < 0:
            self._cur = 0
        else:
            w.hide()
        return len(self._pages) - 1

    def count(self) -> int:
        return len(self._pages)

    def widget(self, i: int) -> QWidget:
        return self._pages[i]

    def currentIndex(self) -> int:
        return self._cur

    def currentWidget(self) -> QWidget | None:
        return self._pages[self._cur] if self._pages else None

    def setCurrentIndex(self, i: int) -> None:
        if i == self._cur or not 0 <= i < len(self._pages):
            return
        for n, w in enumerate(self._pages):
            w.setVisible(n == i)
        self._cur = i
        self.currentChanged.emit(i)


class ImagesWidget(QWidget):
    title = "AI Images"

    def __init__(self, ctx, addon=None, parent=None):
        super().__init__(parent)
        self._use_existing = 0
        self.ctx = ctx
        self.addon = addon
        self.s = ctx.settings
        self.st = wf.normalize(self.s.get("img_settings"))
        self.info: dict | None = None
        self.fpaths: dict = {}
        self.cancel = threading.Event()
        self.busy = False
        self.last_seed: int | None = None
        self._download: models.Download | None = None
        self._loading = False
        self.b = _Bridge()
        self.presets: dict = _read_json(presets_path(), {})
        self.gallery: list = [g for g in _read_json(gallery_path(), []) if isinstance(g, dict)]
        self._build()
        self._wire()
        self.load_form()
        self._load_gallery()
        ImageEngine.listeners.append(self.b.log.emit)
        for line in list(ImageEngine.log)[-200:]:
            self.raw.append(line)
        self._timer = QTimer(self)
        self._timer.setInterval(3000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.refresh_lists()
        self._update_where()

    # =========================================================================== UI
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        root.addWidget(h1("AI Images"))
        root.addWidget(muted("Describe a picture, pick a model, press Generate. Everything runs on your own "
                             "computer with ComfyUI."))

        # ---- engine
        c, cl = card()
        from swale.ui.engine_toggle import EngineToggle
        self.engine_toggle = EngineToggle("image engine (ComfyUI)", start=self._engine_start,
                                          stop=ImageEngine.stop, is_running=ImageEngine.running,
                                          status=ImageEngine.status_text)
        self.engine_toggle.setToolTip("Starts ComfyUI in the background (it loads models into your graphics card "
                                      "when you generate) or stops it to free that memory. Closing Swale always "
                                      "stops a ComfyUI that Swale started.")
        self.engine_toggle.button.clicked.disconnect()
        self.engine_toggle.button.clicked.connect(self.toggle_engine)
        cl.addWidget(self.engine_toggle)
        self.where = muted("")
        cl.addWidget(self.where)
        row = QHBoxLayout()
        self.btn_change = QPushButton("Change ComfyUI…")
        self.btn_change.setToolTip("Use a different ComfyUI folder, an extra models folder, another port or "
                                   "extra launch options.")
        self.btn_web = QPushButton("Open ComfyUI in browser")
        self.btn_web.setToolTip("ComfyUI's own node editor, for anything this tab doesn't do.")
        row.addWidget(self.btn_change)
        row.addWidget(self.btn_web)
        row.addStretch(1)
        cl.addLayout(row)
        cl.addWidget(help_label("Generate starts the engine by itself when it's stopped; it then keeps running "
                                "until you press Stop or close Swale."))
        root.addWidget(c)

        # ---- problem banner
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        bl = QVBoxLayout(self.banner)
        bl.setContentsMargins(14, 10, 14, 10)
        self.banner_text = QLabel()
        self.banner_text.setWordWrap(True)
        self.banner_text.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.banner_text.setOpenExternalLinks(True)
        bl.addWidget(self.banner_text)
        self.banner_row = QHBoxLayout()
        bl.addLayout(self.banner_row)
        self.banner.hide()
        root.addWidget(self.banner)

        # ---- model
        c, cl = card()
        cl.addWidget(QLabel("<b>Model</b>"))
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(4)
        g.setColumnStretch(1, 1)
        self.type = QComboBox()
        for t in wf.TYPES:
            self.type.addItem(wf.TYPE_LABELS[t], t)
        self.type_help = help_label("")
        self._row(g, 0, "Model type", self.type, self.type_help)
        cl.addLayout(g)
        self.pages = _FitStack()
        # checkpoint
        p = QWidget()
        pg = QGridLayout(p)
        pg.setContentsMargins(0, 0, 0, 0)
        pg.setColumnStretch(1, 1)
        self.ck_model = FileCombo()
        self.ck_vae = FileCombo("Built into the checkpoint (recommended)")
        self.ck_skip = QComboBox()
        for label, v in (("-2 (recommended for Pony / Illustrious)", -2), ("-1 (no skip)", -1), ("Off", 0)):
            self.ck_skip.addItem(label, v)
        self._row(pg, 0, "Checkpoint", self.ck_model, help_label("The model file (.safetensors) from "
                                                                 "models/checkpoints."))
        self._row(pg, 2, "VAE", self.ck_vae, help_label("Turns the result into a picture. Keep the built-in one "
                                                        "unless colours look washed out - then try sdxl_vae."))
        self._row(pg, 4, "CLIP skip", self.ck_skip, help_label("Skips the text encoder's last layer. Pony and "
                                                               "Illustrious are made for -2; SDXL and SD 1.5 "
                                                               "usually use -1."))
        self.pages.addWidget(p)
        # diffusion
        p = QWidget()
        pg = QGridLayout(p)
        pg.setContentsMargins(0, 0, 0, 0)
        pg.setColumnStretch(1, 1)
        self.df_model = FileCombo()
        self.df_dtype = QComboBox()
        self.df_clip = FileCombo()
        self.df_clip2 = FileCombo("None (Krea 2 needs only one)")
        self.df_ctype = QComboBox()
        self.df_vae = FileCombo()
        self.df_guid = QDoubleSpinBox()
        self.df_guid.setRange(0.0, 30.0)
        self.df_guid.setSingleStep(0.5)
        self._row(pg, 0, "Diffusion model", self.df_model, help_label("The image model alone, from "
                                                                      "models/diffusion_models (e.g. Krea 2)."))
        self._row(pg, 2, "Weight type", self.df_dtype, help_label("Leave on default. fp8 uses less graphics "
                                                                   "memory at a small quality cost."))
        self._row(pg, 4, "Text encoder", self.df_clip, help_label("Reads your prompt. Krea 2: "
                                                                  "qwen3vl_4b_fp8_scaled. Flux: clip_l."))
        self._row(pg, 6, "Second text encoder", self.df_clip2, help_label("Only for models with two, like Flux "
                                                                          "(t5xxl)."))
        self._row(pg, 8, "Text encoder type", self.df_ctype, help_label("Tells ComfyUI which model family the "
                                                                        "encoder belongs to: krea2 for Krea 2, "
                                                                        "flux for Flux."))
        self._row(pg, 10, "VAE", self.df_vae, help_label("Krea 2 uses qwen_image_vae; Flux uses ae."))
        self.df_guid_help = help_label("Flux only: how strongly it follows the prompt (3.5 is typical). "
                                       "Keep CFG at 1 with Flux.")
        self._row(pg, 12, "Flux guidance", self.df_guid, self.df_guid_help)
        self.pages.addWidget(p)
        # anima
        p = QWidget()
        pg = QGridLayout(p)
        pg.setContentsMargins(0, 0, 0, 0)
        pg.setColumnStretch(1, 1)
        self.an_model = FileCombo()
        self.an_clip = FileCombo()
        self.an_vae = FileCombo()
        self._row(pg, 0, "Anima model", self.an_model, help_label("From models/diffusion_models. An Anima file "
                                                                  "sitting in models/checkpoints is listed too."))
        self._row(pg, 2, "Text encoder", self.an_clip, help_label("Anima needs qwen_3_06b_base "
                                                                  "(models/text_encoders)."))
        self._row(pg, 4, "VAE", self.an_vae, help_label("Anima needs qwen_image_vae (models/vae)."))
        self.pages.addWidget(p)
        cl.addWidget(self.pages)
        row = QHBoxLayout()
        self.btn_refresh = QPushButton("Refresh lists")
        self.btn_refresh.setToolTip("Read the model folders again (after you added or renamed files).")
        self.lists_note = help_label("")
        row.addWidget(self.btn_refresh)
        row.addWidget(self.lists_note, 1)
        cl.addLayout(row)
        root.addWidget(c)

        # ---- LoRAs
        lw = QWidget()
        ll = QVBoxLayout(lw)
        ll.setContentsMargins(0, 0, 0, 0)
        self.lora_help = help_label("")
        ll.addWidget(self.lora_help)
        self.lora_rows = [LoraRow(i + 1) for i in range(wf.MAX_LORAS)]
        for r in self.lora_rows:
            ll.addWidget(r)
        c, cl = card()
        self.lora_box = Collapsible("LoRAs (optional add-ons for a style or character)", lw, False)
        cl.addWidget(self.lora_box)
        root.addWidget(c)

        # ---- prompt
        c, cl = card()
        cl.addWidget(QLabel("<b>Prompt</b>"))
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("Describe the picture, e.g. a cosy cabin by a lake at sunrise, mist, "
                                       "soft light, detailed")
        self.prompt.setMinimumHeight(100)
        cl.addWidget(self.prompt)
        cl.addWidget(QLabel("Negative prompt"))
        self.negative = QPlainTextEdit()
        self.negative.setPlaceholderText("What you don't want (optional)")
        self.negative.setMaximumHeight(70)
        cl.addWidget(self.negative)
        self.neg_help = help_label("")
        cl.addWidget(self.neg_help)
        root.addWidget(c)

        # ---- settings
        c, cl = card()
        top = QHBoxLayout()
        top.addWidget(QLabel("<b>Settings</b>"))
        top.addStretch(1)
        top.addWidget(QLabel("Preset"))
        self.preset = QComboBox()
        self.preset.setMinimumWidth(180)
        self.btn_psave = QPushButton("Save…")
        self.btn_pdel = QPushButton("Delete")
        top.addWidget(self.preset)
        top.addWidget(self.btn_psave)
        top.addWidget(self.btn_pdel)
        cl.addLayout(top)
        cl.addWidget(help_label("A preset saves the model type, files, LoRAs, prompts and every setting below."))
        g = QGridLayout()
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(4)
        g.setColumnStretch(1, 1)
        sz = QWidget()
        szl = QHBoxLayout(sz)
        szl.setContentsMargins(0, 0, 0, 0)
        self.size_preset = QComboBox()
        self.size_preset.addItem("Custom", None)
        for label, w, h in wf.SIZE_PRESETS:
            self.size_preset.addItem(label, (w, h))
        self.width_ = QSpinBox()
        self.height_ = QSpinBox()
        for s in (self.width_, self.height_):
            s.setRange(64, 4096)
            s.setSingleStep(64)
        szl.addWidget(self.size_preset)
        szl.addWidget(self.width_)
        szl.addWidget(QLabel("×"))
        szl.addWidget(self.height_)
        szl.addStretch(1)
        self.size_help = help_label("")
        self._row(g, 0, "Size", sz, self.size_help)
        self.steps = QSpinBox()
        self.steps.setRange(1, 150)
        self._row(g, 2, "Steps", self.steps, help_label("How many refining passes. More is slower; past ~30 it "
                                                        "rarely gets better. Krea 2 and Anima Turbo need 8-10."))
        self.cfg = QDoubleSpinBox()
        self.cfg.setRange(0.0, 30.0)
        self.cfg.setSingleStep(0.5)
        self.cfg.setDecimals(1)
        self._row(g, 4, "CFG (prompt strength)", self.cfg,
                  help_label("How strictly the picture follows the prompt. 5-7 for checkpoints; 1 for Krea 2 / "
                             "Anima Turbo. Too high looks harsh and over-saturated."))
        sm = QWidget()
        sml = QHBoxLayout(sm)
        sml.setContentsMargins(0, 0, 0, 0)
        self.sampler = QComboBox()
        self.scheduler = QComboBox()
        sml.addWidget(self.sampler, 1)
        sml.addWidget(QLabel("Scheduler"))
        sml.addWidget(self.scheduler, 1)
        self._row(g, 6, "Sampler", sm, help_label("The method used for each step. The defaults suit this model "
                                                  "type; dpmpp_2m + karras and euler + simple are safe picks."))
        sd = QWidget()
        sdl = QHBoxLayout(sd)
        sdl.setContentsMargins(0, 0, 0, 0)
        self.seed = QLineEdit()
        self.seed.setMaximumWidth(200)
        from PySide6.QtGui import QRegularExpressionValidator
        from PySide6.QtCore import QRegularExpression
        self.seed.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,15}")))
        self.random_seed = QCheckBox("New random seed each time")
        self.btn_last_seed = QPushButton("Use last seed")
        self.btn_last_seed.setEnabled(False)
        sdl.addWidget(self.seed)
        sdl.addWidget(self.random_seed)
        sdl.addWidget(self.btn_last_seed)
        sdl.addStretch(1)
        self._row(g, 8, "Seed", sd, help_label("The starting noise. The same seed with the same settings makes "
                                               "the same picture - handy for small tweaks."))
        bt = QWidget()
        btl = QHBoxLayout(bt)
        btl.setContentsMargins(0, 0, 0, 0)
        self.batch = QSpinBox()
        self.batch.setRange(1, 16)
        self.runs = QSpinBox()
        self.runs.setRange(1, 100)
        btl.addWidget(self.batch)
        btl.addWidget(QLabel("Runs"))
        btl.addWidget(self.runs)
        btl.addStretch(1)
        self._row(g, 10, "Batch size", bt, help_label("Batch = pictures made together in one go (uses more "
                                                      "graphics memory). Runs = how many times in a row."))
        cl.addLayout(g)
        row = QHBoxLayout()
        self.btn_reset = QPushButton("Reset to this model type's defaults")
        row.addWidget(self.btn_reset)
        row.addStretch(1)
        cl.addLayout(row)
        root.addWidget(c)

        # ---- output
        c, cl = card()
        cl.addWidget(QLabel("<b>Save pictures to</b>"))
        self.out_dir = FolderPicker(self.s.get("img_out_dir") or default_out_dir())
        cl.addWidget(self.out_dir)
        row = QHBoxLayout()
        row.addWidget(QLabel("File names start with"))
        self.prefix = QLineEdit(self.s.get("img_prefix") or "Swale")
        self.prefix.setMaximumWidth(220)
        row.addWidget(self.prefix)
        row.addWidget(help_label("…followed by the date, time and seed. Nothing is ever overwritten."), 1)
        cl.addLayout(row)
        root.addWidget(c)

        # ---- generate
        c, cl = card()
        row = QHBoxLayout()
        self.btn_gen = QPushButton("Generate")
        self.btn_gen.setObjectName("bigbutton")
        self.btn_gen.setMinimumWidth(220)
        self.btn_gen.setCursor(Qt.PointingHandCursor)
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        row.addWidget(self.btn_gen)
        row.addWidget(self.btn_cancel)
        row.addStretch(1)
        cl.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        cl.addWidget(self.bar)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        self.state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        cl.addWidget(self.state)
        cl.addWidget(help_label("Ctrl+Enter generates too."))
        root.addWidget(c)

        # ---- gallery
        c, cl = card()
        top = QHBoxLayout()
        top.addWidget(QLabel("<b>Results</b>"))
        top.addStretch(1)
        self.btn_open_out = QPushButton("Open folder")
        self.btn_clear_gal = QPushButton("Clear list")
        self.btn_clear_gal.setToolTip("Empties this list. The picture files stay in their folder.")
        top.addWidget(self.btn_open_out)
        top.addWidget(self.btn_clear_gal)
        cl.addLayout(top)
        self.gal = QListWidget()
        self.gal.setViewMode(QListView.IconMode)
        self.gal.setIconSize(QSize(THUMB, THUMB))
        self.gal.setGridSize(QSize(THUMB + 16, THUMB + 16))
        self.gal.setResizeMode(QListView.Adjust)
        self.gal.setMovement(QListView.Static)
        self.gal.setSelectionMode(QAbstractItemView.SingleSelection)
        self.gal.setMinimumHeight(THUMB * 2 + 50)
        self.gal.setContextMenuPolicy(Qt.CustomContextMenu)
        cl.addWidget(self.gal)
        cl.addWidget(help_label("Double-click a picture to open it. Right-click for its folder, its settings "
                                "and seed."))
        root.addWidget(c)

        self.raw = RawLog()
        self.raw.box.btn.setText("▸  Show ComfyUI log")
        self.raw.box._title = "Show ComfyUI log"
        root.addWidget(self.raw)
        root.addStretch(1)
        self._refresh_presets()

    @staticmethod
    def _row(g: QGridLayout, r: int, label: str, w: QWidget, help_w: QWidget | None = None) -> None:
        l = QLabel(label)
        l.setMinimumWidth(150)          # every box lines up, whichever model type is shown
        l.setMinimumHeight(30)
        l.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        g.addWidget(l, r, 0, Qt.AlignTop | Qt.AlignLeft)
        g.addWidget(w, r, 1)
        if help_w is not None:
            g.addWidget(help_w, r + 1, 1)

    def _wire(self) -> None:
        self.type.currentIndexChanged.connect(self._type_changed)
        self.btn_refresh.clicked.connect(lambda: self.refresh_lists(force=True))
        self.btn_change.clicked.connect(self.change_comfy)
        self.btn_web.clicked.connect(self.open_web)
        self.btn_gen.clicked.connect(self.generate)
        self.btn_cancel.clicked.connect(self.cancel_job)
        self.btn_reset.clicked.connect(self.reset_type)
        self.btn_psave.clicked.connect(self._save_preset_dialog)
        self.btn_pdel.clicked.connect(self._delete_preset)
        self.preset.activated.connect(lambda _i: self.apply_preset(self.preset.currentData()))
        self.btn_last_seed.clicked.connect(self._use_last_seed)
        self.btn_open_out.clicked.connect(lambda: open_folder(self.out_dir.path() or default_out_dir()))
        self.btn_clear_gal.clicked.connect(self.clear_gallery)
        self.gal.itemDoubleClicked.connect(lambda it: self._open_file(it.data(Qt.UserRole)["path"]))
        self.gal.customContextMenuRequested.connect(self._gal_menu)
        self.size_preset.activated.connect(self._size_picked)
        for w in (self.width_, self.height_):
            w.valueChanged.connect(self._size_edited)
        self.cfg.valueChanged.connect(self._update_hints)
        self.negative.textChanged.connect(self._update_hints)
        self.random_seed.toggled.connect(lambda on: self.seed.setEnabled(not on))
        for cb in (self.ck_model, self.df_model, self.an_model):
            cb.currentIndexChanged.connect(self._model_changed)
        self.df_clip2.currentIndexChanged.connect(self._update_hints)
        self.df_ctype.currentIndexChanged.connect(self._update_hints)
        sc = QShortcut(QKeySequence("Ctrl+Return"), self)
        sc.setContext(Qt.WidgetWithChildrenShortcut)
        sc.activated.connect(self.generate)
        sc2 = QShortcut(QKeySequence("Ctrl+Enter"), self)
        sc2.setContext(Qt.WidgetWithChildrenShortcut)
        sc2.activated.connect(self.generate)
        b = self.b
        b.progress.connect(self._on_progress)
        b.image.connect(self._on_image)
        b.done.connect(self._on_done)
        b.failed.connect(self._on_failed)
        b.missing.connect(self._on_missing)
        b.engine.connect(self._on_engine)
        b.lists.connect(self._on_lists)
        b.log.connect(self.raw.append)
        b.dl_progress.connect(self._dl_progress)
        b.dl_done.connect(self._dl_done)
        self.engine_toggle.changed.connect(self._engine_changed)

    # =========================================================================== settings <-> form
    @property
    def t(self) -> str:
        return self.st["type"]

    def load_form(self) -> None:
        """Show self.st (the current type's values) in the form."""
        self._loading = True
        try:
            st, t = self.st, self.st["type"]
            p = st["per_type"][t]
            self.type.setCurrentIndex(self.type.findData(t))
            self.pages.setCurrentIndex(wf.TYPES.index(t))
            self.type_help.setText(wf.TYPE_HELP[t])
            self._fill_files()
            self.prompt.setPlainText(st.get("prompt", ""))
            self.negative.setPlainText(p.get("negative", ""))
            self.width_.setValue(int(p["width"]))
            self.height_.setValue(int(p["height"]))
            self.steps.setValue(int(p["steps"]))
            self.cfg.setValue(float(p["cfg"]))
            self._fill_combo(self.sampler, self._opts("KSampler", "sampler_name", SAMPLERS), p["sampler"])
            self._fill_combo(self.scheduler, self._opts("KSampler", "scheduler", SCHEDULERS), p["scheduler"])
            self.seed.setText(str(int(st.get("seed") or 0)))
            self.random_seed.setChecked(bool(st.get("random_seed", True)))
            self.seed.setEnabled(not self.random_seed.isChecked())
            self.batch.setValue(int(st.get("batch", 1)))
            self.runs.setValue(int(st.get("runs", 1)))
            if t == "checkpoint":
                self.ck_skip.setCurrentIndex(max(0, self.ck_skip.findData(int(p.get("clip_skip", -2)))))
            if t == "diffusion":
                self.df_guid.setValue(float(p.get("guidance", 3.5)))
            self._sync_size_preset()
            self.lora_help.setText(
                "Each LoRA nudges the model toward a style, character or concept. Use LoRAs made for the same "
                "base model (SDXL / Pony / Illustrious / SD 1.5 don't mix); add their trigger words to the "
                "prompt yourself." if t == "checkpoint" else
                "Model-only LoRAs for " + ("Anima." if t == "anima" else "this model (e.g. Krea 2 LoRAs for Krea 2).")
                + " Add trigger words to the prompt yourself.")
            if any(l.get("on") for l in p["loras"]):
                self.lora_box.set_open(True)
        finally:
            self._loading = False
        self._update_hints()
        self._check_type_warning()

    def _opts(self, node: str, inp: str, fallback: list) -> list:
        return (wf.combo(self.info, node, inp) if self.info else None) or fallback

    @staticmethod
    def _fill_combo(cb: QComboBox, options: list, current: str) -> None:
        cb.blockSignals(True)
        cb.clear()
        for o in options:
            cb.addItem(o, o)
        if current and current not in options:
            cb.addItem(current, current)
        cb.setCurrentIndex(max(0, cb.findData(current)))
        cb.blockSignals(False)

    def _files(self, folder: str):
        return wf.file_list(self.info, folder) if self.info else None

    def _fill_files(self) -> None:
        t = self.t
        p = self.st["per_type"][t]
        if t == "checkpoint":
            self.ck_model.fill(self._files("checkpoints"), p["model"])
            self.ck_vae.fill(self._files("vae"), p.get("vae", ""))
        elif t == "diffusion":
            self.df_model.fill(self._files("diffusion_models"), p["model"])
            self._fill_combo(self.df_dtype, self._opts("UNETLoader", "weight_dtype", DTYPES), p.get("weight_dtype") or "default")
            self.df_clip.fill(self._files("text_encoders"), p.get("clip", ""))
            self.df_clip2.fill(self._files("text_encoders"), p.get("clip2", ""))
            types = self._opts("CLIPLoader", "type", CLIP_TYPES)
            types = types + [x for x in (wf.combo(self.info, "DualCLIPLoader", "type") or []) if x not in types] \
                if self.info else types
            self._fill_combo(self.df_ctype, types, p.get("clip_type") or "krea2")
            self.df_vae.fill(self._files("vae"), p.get("vae", ""))
        else:
            self.an_model.fill(wf.anima_models(self.info) if self.info else None, p["model"],
                               labels=lambda o: (wf.strip_prefix(o) + "  (in checkpoints)") if o.startswith(wf.CKPT_PREFIX) else o)
            self.an_clip.fill(self._files("text_encoders"), p.get("clip", ""))
            self.an_vae.fill(self._files("vae"), p.get("vae", ""))
        loras = self._files("loras")
        for row, d in zip(self.lora_rows, p["loras"]):
            row.set(d, loras)

    def collect(self) -> dict:
        """Read the form into self.st (current type) and return it."""
        if self._loading:
            return self.st
        st, t = self.st, self.t
        p = st["per_type"][t]
        st["prompt"] = self.prompt.toPlainText()
        p["negative"] = self.negative.toPlainText()
        p["width"], p["height"] = self.width_.value(), self.height_.value()
        p["steps"], p["cfg"] = self.steps.value(), round(self.cfg.value(), 2)
        p["sampler"] = self.sampler.currentData() or p["sampler"]
        p["scheduler"] = self.scheduler.currentData() or p["scheduler"]
        try:
            st["seed"] = int(self.seed.text() or 0)
        except ValueError:
            st["seed"] = 0
        st["random_seed"] = self.random_seed.isChecked()
        st["batch"], st["runs"] = self.batch.value(), self.runs.value()
        if t == "checkpoint":
            p["model"], p["vae"] = self.ck_model.value(), self.ck_vae.value()
            p["clip_skip"] = int(self.ck_skip.currentData())
        elif t == "diffusion":
            p["model"], p["clip"], p["clip2"], p["vae"] = (self.df_model.value(), self.df_clip.value(),
                                                           self.df_clip2.value(), self.df_vae.value())
            p["weight_dtype"] = self.df_dtype.currentData() or "default"
            p["clip_type"] = self.df_ctype.currentData() or "krea2"
            p["guidance"] = round(self.df_guid.value(), 2)
        else:
            p["model"], p["clip"], p["vae"] = self.an_model.value(), self.an_clip.value(), self.an_vae.value()
        p["loras"] = [r.get() for r in self.lora_rows]
        return st

    def store_settings(self) -> None:
        self.collect()
        self.s.set("img_settings", copy.deepcopy(self.st))
        self.s.set("img_out_dir", self.out_dir.path())
        self.s.set("img_prefix", self.prefix.text().strip() or "Swale")
        self.s.save()

    def set_type(self, t: str, model: str | None = None) -> None:
        if t not in wf.TYPES:
            return
        self.collect()
        self.st["type"] = t
        if model is not None:
            self.st["per_type"][t]["model"] = model
        self.load_form()
        self.store_settings()

    def _type_changed(self, _i: int) -> None:
        if self._loading:
            return
        new = self.type.currentData()
        self.collect()                       # saves the old type's values
        self.st["type"] = new
        self.load_form()
        self.store_settings()

    def reset_type(self) -> None:
        keep_model = self.collect()["per_type"][self.t]["model"]
        d = wf.defaults_for(self.t)
        d["model"] = keep_model
        self.st["per_type"][self.t] = d
        self.load_form()
        self._auto_pick()
        self.store_settings()
        self.state.setText(f"{wf.TYPE_LABELS[self.t]}: back to the recommended settings.")

    # =========================================================================== hints
    def _update_hints(self, *_):
        if self._loading:
            return
        t = self.t
        cfg = self.cfg.value()
        neg = self.negative.toPlainText().strip()
        if cfg <= 1.0001 and neg:
            self.neg_help.setText("⚠ With CFG at 1 the negative prompt has no effect. Raise CFG above 1 or leave "
                                  "it empty.")
        elif t == "checkpoint":
            self.neg_help.setText("Things to avoid. The default is a common list for SDXL / Pony / Illustrious; "
                                  "clear it for none.")
        elif t == "anima":
            self.neg_help.setText("Only used when CFG is above 1. Anima Turbo runs at CFG 1, so leave it empty; "
                                  "for Anima Base (CFG 4-6) try: " + wf.ANIMA_NEG)
        else:
            self.neg_help.setText("Only used when CFG is above 1 (Krea 2 and Flux run at 1, so it's usually "
                                  "left empty).")
        mp = self.width_.value() * self.height_.value() / 1048576
        self.size_help.setText(f"{self.width_.value()} × {self.height_.value()} ({mp:.2f} megapixels). Bigger is "
                               "slower and needs more graphics memory. SDXL / Pony / Illustrious / Krea like about "
                               "1 megapixel; SD 1.5 likes 512.")
        flux = t == "diffusion" and (self.df_ctype.currentData() == "flux" or bool(self.df_clip2.value()))
        self.df_guid.setEnabled(flux)
        self.df_guid_help.setEnabled(flux)

    def _sync_size_preset(self) -> None:
        wh = (self.width_.value(), self.height_.value())
        i = next((i for i in range(1, self.size_preset.count()) if self.size_preset.itemData(i) == wh), 0)
        self.size_preset.setCurrentIndex(i)

    def _size_picked(self, i: int) -> None:
        wh = self.size_preset.itemData(i)
        if wh:
            self.width_.blockSignals(True)
            self.height_.blockSignals(True)
            self.width_.setValue(wh[0])
            self.height_.setValue(wh[1])
            self.width_.blockSignals(False)
            self.height_.blockSignals(False)
            self._update_hints()

    def _size_edited(self, *_):
        if not self._loading:
            self._sync_size_preset()
            self._update_hints()

    # =========================================================================== banner
    def show_banner(self, html: str, actions: list[tuple[str, object]] | None = None) -> None:
        self._banner_kind = ""
        self.banner_text.setText(html)
        while self.banner_row.count():
            it = self.banner_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for label, fn in actions or []:
            b = QPushButton(label)
            b.clicked.connect(fn)
            self.banner_row.addWidget(b)
        self.banner_row.addStretch(1)
        x = QPushButton("Dismiss")
        x.clicked.connect(self.banner.hide)
        self.banner_row.addWidget(x)
        self.banner.show()

    def _model_changed(self, *_):
        if not self._loading:
            self.collect()
            self._check_type_warning()

    def _check_type_warning(self) -> None:
        if not self.info:
            return
        name = self.st["per_type"][self.t]["model"]
        msg, suggest = models.type_warning(self.t, name, self.info, self.fpaths)
        if not msg:
            if not self.banner.isHidden() and getattr(self, "_banner_kind", "") == "type":
                self.banner.hide()
            return
        target = name
        if suggest == "anima" and self.t == "checkpoint":
            target = wf.CKPT_PREFIX + name
        elif self.t == "anima":
            target = wf.strip_prefix(name)
        self.show_banner(f"<b>Wrong model type?</b> {msg}",
                         [(f"Switch to {wf.TYPE_LABELS[suggest].split(' (')[0]}",
                           lambda: self.set_type(suggest, target))])
        self._banner_kind = "type"

    # =========================================================================== engine
    def _update_where(self) -> None:
        inst = config.install()
        if not inst:
            self.where.setText("ComfyUI: not set up - use Change ComfyUI… or the Add-ons tab.")
            return
        cfg = config.load()
        extra = f" · extra models: {cfg['extra_models']}" if cfg.get("extra_models") else ""
        where = inst.label if os.path.expanduser(inst.label) in (inst.root, str(Path(inst.root))) \
            else f"{inst.label} - {inst.root}"
        self.where.setText(f"ComfyUI: {where}{extra}")
        why = config.problem()
        if why:
            self.where.setText(self.where.text() + f"\n⚠ {why}")

    def _engine_start(self, use_existing: int = 0) -> None:
        port, self._use_existing = self._use_existing, 0      # the answer counts for this one start only
        ImageEngine.start(use_existing=port)

    def ask_existing(self) -> int | None:
        """A ComfyUI is already running (started outside Swale): use it? Returns its port, 0 = start
        Swale's own, None = cancel."""
        port = ImageEngine.find_running()
        if not port:
            return 0
        box = QMessageBox(self)
        box.setWindowTitle("AI Images")
        box.setText(f"A ComfyUI is already running on this computer (127.0.0.1:{port}).")
        box.setInformativeText("Swale can use it - it won't be stopped when you close Swale or press Stop. "
                               "Starting a second one would need its own graphics memory.")
        use = box.addButton("Use it", QMessageBox.AcceptRole)
        own = box.addButton("Start Swale's own anyway", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Cancel)
        box.setDefaultButton(use)
        box.exec()
        if box.clickedButton() is use:
            return port
        if box.clickedButton() is own:
            return 0
        return None

    def toggle_engine(self) -> None:
        tg = self.engine_toggle
        if tg.busy:
            return
        if tg.running():
            tg.stop()
            return
        why = config.problem()
        if why:
            self.show_banner(f"<b>Can't start the image engine.</b> {why}", [("Change ComfyUI…", self.change_comfy)])
            return
        choice = self.ask_existing()
        if choice is None:
            return
        self._use_existing = choice
        tg.start()

    def _engine_changed(self, running: bool) -> None:
        self._update_where()
        if running:
            self.refresh_lists()
        elif self.engine_toggle.error:
            self.show_banner(f"<b>The image engine didn't start.</b> {self.engine_toggle.error}",
                             [("Show ComfyUI log", lambda: self.raw.box.set_open(True)),
                              ("Change ComfyUI…", self.change_comfy)])

    def _tick(self) -> None:
        if not self.engine_toggle.busy:
            self.engine_toggle.refresh()

    def refresh_lists(self, force: bool = False) -> None:
        if not ImageEngine.running():
            self.lists_note.setText("The lists come from ComfyUI - start the image engine to fill them.")
            if force:
                self.state.setText("Start the image engine first - the lists come from ComfyUI.")
            return
        self.lists_note.setText("Reading the model folders…")

        def work():
            try:
                info = ImageEngine.object_info(refresh=True)
                fp = ImageEngine.folder_paths(refresh=True)
                self.b.lists.emit(info, fp)
            except Exception as e:  # noqa: BLE001
                self.b.lists.emit(None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_lists(self, info, fp) -> None:
        if info is None:
            self.lists_note.setText(f"⚠ Couldn't read the lists from ComfyUI: {fp}")
            return
        self.collect()
        self.info, self.fpaths = info, fp or {}
        self.load_form()
        self._auto_pick()
        n = {f: len(wf.file_list(info, f)) for f in ("checkpoints", "diffusion_models", "loras")}
        self.lists_note.setText(f"Found {n['checkpoints']} checkpoints, {n['diffusion_models']} diffusion models, "
                                f"{n['loras']} LoRAs.")
        if "krea2" not in (wf.combo(info, "CLIPLoader", "type") or []) and self.t == "diffusion" and \
                self.st["per_type"]["diffusion"].get("clip_type") == "krea2":
            self.show_banner("<b>This ComfyUI is too old for Krea 2</b> (no 'krea2' text encoder type). Update "
                             "ComfyUI, or use another model type.")

    def _auto_pick(self) -> None:
        """Fill empty / missing picks with the file each type expects, if it's there."""
        if not self.info:
            return
        changed = False
        for t in wf.TYPES:
            p = self.st["per_type"][t]
            d = wf.DEFAULTS[t]
            if t == "checkpoint":
                lst = wf.file_list(self.info, "checkpoints")
                if p["model"] not in lst and lst:
                    good = [x for x in lst if not models.re.search(r"anima", x, models.re.I)]
                    p["model"] = (good or lst)[0]
                    changed = True
                continue
            for field, folder, pat in (("clip", "text_encoders", r"qwen3vl.?4b" if t == "diffusion" else r"qwen.?3.?0?\.?6b"),
                                       ("vae", "vae", r"qwen.?image.?vae")):
                lst = wf.file_list(self.info, folder)
                if p.get(field) not in lst:
                    pick = models.pick_default(lst, d[field], pat)
                    if pick:
                        p[field] = pick
                        changed = True
            lst = wf.anima_models(self.info) if t == "anima" else wf.file_list(self.info, "diffusion_models")
            if p["model"] not in lst and lst:
                if t == "anima":
                    pick = next((x for x in lst if models.re.search(r"anima", x, models.re.I)), "")
                else:
                    pick = next((x for x in lst if not models.re.search(r"anima", x, models.re.I)), "")
                if pick:
                    p["model"] = pick
                    changed = True
        if changed:
            self.load_form()
            self.store_settings()

    def change_comfy(self) -> None:
        from .setup_dialog import SetupDialog
        d = SetupDialog(self)
        if d.exec() != SetupDialog.Accepted:
            return
        c = d.result_choice()
        if not c:
            return
        opts = {k: c[k] for k in ("port", "extra_models", "extra_args")}
        if c["mode"] == "private":
            if config.install() and config.install().kind == "private" and not self.addon.runtime_stale():
                config.update(**opts)
                self.state.setText("Settings saved.")
            else:
                card = getattr(getattr(self.ctx.window, "addons_tab", None), "cards", {}).get("images")
                if card is None:
                    return
                self.addon._pending = c
                card.install()
                self.ctx.window.show_tab("Add-ons")
                return
        else:
            try:
                info = self.addon.check_external(c["install"]) if self.addon else ""
            except RuntimeError as e:
                QMessageBox.warning(self, "AI Images", str(e))
                return
            config.update(install=c["install"].to_dict(), mode="external", **opts)
            self.state.setText(f"Now using {c['install'].label}. {info}")
        if self.engine_toggle.running():
            QMessageBox.information(self, "AI Images", "The new setup is used the next time the image engine "
                                                       "starts (press Stop, then Start).")
        self._update_where()

    def open_web(self) -> None:
        if not ImageEngine.running():
            self.state.setText("Start the image engine first.")
            return
        QDesktopServices.openUrl(QUrl(ImageEngine.address()))

    # =========================================================================== generate
    def generate(self) -> None:
        if self.busy:
            return
        self.store_settings()
        if not self.st.get("prompt", "").strip():
            self.state.setText("Type a prompt first - describe the picture you want.")
            self.prompt.setFocus()
            return
        if self.engine_toggle.busy:
            self.state.setText("Wait until the image engine has finished starting / stopping.")
            return
        why = config.problem()
        if why:
            self.show_banner(f"<b>Can't start the image engine.</b> {why}", [("Change ComfyUI…", self.change_comfy)])
            return
        use_existing = 0
        need_start = not ImageEngine.running()
        if need_start:
            ch = self.ask_existing()
            if ch is None:
                return
            use_existing = ch
        out = Path(self.out_dir.path() or default_out_dir()).expanduser()
        prefix = self.prefix.text().strip() or "Swale"
        settings = copy.deepcopy(self.st)
        self.cancel = threading.Event()
        self._set_busy(True)
        self.banner.hide()

        def work():
            try:
                if need_start:
                    self.b.engine.emit("starting")
                    try:
                        ImageEngine.start(use_existing=use_existing)
                    except EngineError as e:
                        self.b.engine.emit("failed:" + str(e))
                        return
                    self.b.engine.emit("started")
                if self.cancel.is_set():
                    self.b.failed.emit("Cancelled", "")
                    return
                self.b.progress.emit(1, "Reading ComfyUI's model lists…")
                info = ImageEngine.object_info(refresh=need_start or self.info is None)
                fp = ImageEngine.folder_paths()
                if need_start or self.info is None:
                    self.b.lists.emit(info, fp)
                miss = models.missing_files(settings, info)
                if miss:
                    for m in miss:
                        d = models.first_dir(m["folder"], fp)
                        m["dir"] = str(d) if d else ""
                    self.b.missing.emit(miss)
                    return
                res = generate.run(ImageEngine.client(), settings, info, out, prefix, self.b.progress.emit,
                                   self.b.image.emit, self.cancel)
                self.b.done.emit(len(res))
            except generate.Cancelled:
                self.b.failed.emit("Cancelled", "")
            except generate.GenerateError as e:
                self.b.failed.emit(str(e), e.hint)
            except Exception as e:  # noqa: BLE001
                self.b.failed.emit(str(e), "")
        threading.Thread(target=work, daemon=True).start()

    def cancel_job(self) -> None:
        self.cancel.set()
        self.state.setText("Cancelling…")
        self.btn_cancel.setEnabled(False)

    def _set_busy(self, on: bool) -> None:
        self.busy = on
        self.btn_gen.setEnabled(not on)
        self.btn_cancel.setEnabled(on)
        self.bar.setVisible(on)
        if on:
            self.bar.setValue(0)
            self.state.setText("Starting…")

    def _on_engine(self, what: str) -> None:
        tg = self.engine_toggle
        if what == "starting":
            tg.busy, tg.error = "start", ""
            tg.refresh()
            self.state.setText("Starting the image engine (ComfyUI) first - this can take up to a minute…")
        elif what == "started":
            tg.busy = ""
            tg.refresh()
            tg.changed.emit(True)
        else:
            tg.busy, tg.error = "", what.split(":", 1)[1]
            tg.refresh()
            self._set_busy(False)
            self.state.setText("⚠ " + tg.error)
            tg.changed.emit(False)

    def _on_progress(self, pct: float, text: str) -> None:
        self.bar.setValue(int(pct * 10))
        self.state.setText(text)

    def _on_image(self, res) -> None:
        self.last_seed = res.seed
        self.btn_last_seed.setEnabled(True)
        entry = {"path": res.path, "seed": res.seed, "settings": res.settings, "created": res.created}
        self.gallery.append(entry)
        self.gallery = self.gallery[-GALLERY_MAX:]
        _write_json(gallery_path(), self.gallery)
        self._add_thumb(entry, front=True)

    def _on_done(self, n: int) -> None:
        self._set_busy(False)
        self.engine_toggle.refresh()
        self.state.setText(f"✔ Saved {n} picture{'s' if n != 1 else ''} to {self.out_dir.path() or default_out_dir()}")
        try:     # a finished picture proves an add-on update works (its backup can go later)
            from swale.core.components import note_success
            note_success("addon-images")
        except Exception:  # noqa: BLE001
            pass

    def _on_failed(self, msg: str, hint: str) -> None:
        self._set_busy(False)
        self.engine_toggle.refresh()
        if msg == "Cancelled":
            self.state.setText("Cancelled.")
            return
        self.state.setText("⚠ " + msg)
        if hint:
            acts = [("Show ComfyUI log", lambda: self.raw.box.set_open(True))]
            if "Anima" in hint and self.t == "checkpoint":
                name = self.st["per_type"]["checkpoint"]["model"]
                acts.insert(0, ("Switch to Anima", lambda: self.set_type("anima", wf.CKPT_PREFIX + name)))
            self._banner_kind = "error"
            self.show_banner(f"<b>What to try:</b> {hint}", acts)

    def _on_missing(self, miss: list) -> None:
        self._set_busy(False)
        first = miss[0]
        if not first["name"]:
            label = {"model": "model file", "clip": "text encoder", "clip2": "second text encoder", "vae": "VAE",
                     "lora": "LoRA"}.get(first["field"], "file")
            d = first.get("dir") or f"ComfyUI's models/{first['folder']} folder"
            self.state.setText(f"⚠ Pick a {label} first.")
            self.show_banner(f"<b>No {label} chosen.</b> If the list is empty, put your .safetensors files in "
                             f"<b>{d}</b> and press Refresh lists.",
                             [("Open that folder", lambda: open_folder(d))] if first.get("dir") else [])
            return
        lines = []
        for m in miss:
            what = (m["what"][0].upper() + m["what"][1:]) if m["what"] else "This file"
            where = m.get("dir") or f"ComfyUI's models/{m['folder']} folder"
            size = f" ({m['size']})" if m.get("size") else ""
            link = f"<br>Download: <a href='{m['url']}'>{m['url']}</a>" if m.get("url") else \
                ("<br>Get it from the same place as the model (for Anima: "
                 f"<a href='{wf.ANIMA_PAGE}'>{wf.ANIMA_PAGE}</a>)." if self.t == "anima" else "")
            lines.append(f"<b>{what}{size} is missing:</b> {m['name']}<br>Put it in: <b>{where}</b>{link}")
        self.state.setText(f"⚠ Missing file: {first['name']}")
        acts = []
        if first.get("url"):
            acts.append(("Open download page", lambda: QDesktopServices.openUrl(QUrl(first["url"]))))
            if first.get("dir"):
                acts.append(("Download it for me", lambda: self.download_file(first)))
        if first.get("dir"):
            acts.append(("Open folder", lambda: open_folder(first["dir"])))
        acts.append(("Refresh lists", lambda: self.refresh_lists(force=True)))
        self._banner_kind = "missing"
        self.show_banner("<br><br>".join(lines) + "<br><br>Swale never downloads models on its own. After adding "
                         "the file, press Refresh lists and Generate again.", acts)

    def download_file(self, m: dict) -> None:
        if self._download:
            return
        dest = Path(m["dir"]) / Path(m["name"]).name
        r = QMessageBox.question(self, "AI Images", f"Download {m['name']}{' (' + m['size'] + ')' if m.get('size') else ''}"
                                 f"\nfrom {m['url']}\ninto {dest.parent}?")
        if r != QMessageBox.Yes:
            return
        self._download = models.Download(m["url"], dest)
        self.bar.show()
        self.bar.setValue(0)
        self.btn_gen.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.btn_cancel.clicked.disconnect()
        self.btn_cancel.clicked.connect(lambda: self._download and self._download.cancel.set())
        self.state.setText(f"Downloading {m['name']}…")

        def work():
            try:
                p = self._download.run(lambda n, t: self.b.dl_progress.emit(n, t))
                self.b.dl_done.emit(str(p), "")
            except Exception as e:  # noqa: BLE001
                self.b.dl_done.emit("", str(e))
        threading.Thread(target=work, daemon=True).start()

    def _dl_progress(self, n: int, t: int) -> None:
        if t:
            self.bar.setValue(int(1000 * n / t))
        self.state.setText(f"Downloading… {n / 1e6:.0f}" + (f" of {t / 1e6:.0f} MB" if t else " MB"))

    def _dl_done(self, path: str, err: str) -> None:
        self._download = None
        self.bar.hide()
        self.btn_gen.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.disconnect()
        self.btn_cancel.clicked.connect(self.cancel_job)
        if err:
            self.state.setText(f"⚠ {err}")
            return
        self.banner.hide()
        self.state.setText(f"✔ Downloaded {Path(path).name}. Press Generate.")
        self.refresh_lists()

    # =========================================================================== presets
    def _refresh_presets(self, select: str = "") -> None:
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItem("(choose a preset)", "")
        for name in sorted(self.presets, key=str.lower):
            self.preset.addItem(name, name)
        if select:
            self.preset.setCurrentIndex(max(0, self.preset.findData(select)))
        self.preset.blockSignals(False)
        self.btn_pdel.setEnabled(bool(self.presets))

    def save_preset(self, name: str) -> None:
        self.collect()
        st = copy.deepcopy(self.st)
        self.presets[name] = {"type": st["type"], "prompt": st["prompt"], "seed": st["seed"],
                              "random_seed": st["random_seed"], "batch": st["batch"], "runs": st["runs"],
                              "values": st["per_type"][st["type"]]}
        _write_json(presets_path(), self.presets)
        self._refresh_presets(name)

    def apply_preset(self, name: str) -> None:
        pr = self.presets.get(name or "")
        if not pr:
            return
        self.collect()
        t = pr.get("type") if pr.get("type") in wf.TYPES else "checkpoint"
        self.st["type"] = t
        for k in ("prompt", "seed", "random_seed", "batch", "runs"):
            if k in pr:
                self.st[k] = pr[k]
        merged = wf.normalize({"type": t, "per_type": {t: pr.get("values", {})}})
        self.st["per_type"][t] = merged["per_type"][t]
        self.load_form()
        self.store_settings()
        self.state.setText(f"Preset '{name}' loaded.")

    def delete_preset(self, name: str) -> None:
        if self.presets.pop(name, None) is not None:
            _write_json(presets_path(), self.presets)
            self._refresh_presets()

    def _save_preset_dialog(self) -> None:
        name, ok = QInputDialog.getText(self, "Save preset", "Preset name:", text=self.preset.currentData() or "")
        if ok and name.strip():
            self.save_preset(name.strip())

    def _delete_preset(self) -> None:
        name = self.preset.currentData()
        if name and QMessageBox.question(self, "Delete preset", f"Delete the preset '{name}'?") == QMessageBox.Yes:
            self.delete_preset(name)

    def _use_last_seed(self) -> None:
        if self.last_seed is not None:
            self.random_seed.setChecked(False)
            self.seed.setText(str(self.last_seed))

    # =========================================================================== gallery
    def _load_gallery(self) -> None:
        self.gallery = [g for g in self.gallery if g.get("path") and Path(g["path"]).exists()][-GALLERY_MAX:]
        for g in self.gallery[-60:]:
            self._add_thumb(g, front=True)
        if self.gallery:
            self.last_seed = self.gallery[-1].get("seed")
            self.btn_last_seed.setEnabled(self.last_seed is not None)

    def _add_thumb(self, g: dict, front: bool = False) -> None:
        pm = QPixmap(g["path"])
        if pm.isNull():
            return
        it = QListWidgetItem(QIcon(pm.scaled(THUMB, THUMB, Qt.KeepAspectRatio, Qt.SmoothTransformation)), "")
        st = g.get("settings") or {}
        t = st.get("type", "")
        model = wf.strip_prefix(((st.get("per_type") or {}).get(t) or {}).get("model", ""))
        it.setToolTip(f"{Path(g['path']).name}\nSeed {g.get('seed')}\n{wf.TYPE_LABELS.get(t, t)}: {model}\n\n"
                      f"{(st.get('prompt') or '')[:300]}")
        it.setData(Qt.UserRole, g)
        if front:
            self.gal.insertItem(0, it)
        else:
            self.gal.addItem(it)

    @staticmethod
    def _open_file(path: str) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _gal_menu(self, pos) -> None:
        it = self.gal.itemAt(pos)
        if not it:
            return
        g = it.data(Qt.UserRole)
        m = QMenu(self)
        m.addAction("Open picture", lambda: self._open_file(g["path"]))
        m.addAction("Open its folder", lambda: open_folder(str(Path(g["path"]).parent)))
        m.addAction("Use these settings again", lambda: self.reuse(g))
        m.addAction(f"Copy seed ({g.get('seed')})", lambda: QApplication.clipboard().setText(str(g.get("seed"))))
        m.addSeparator()
        m.addAction("Remove from this list", lambda: self._remove_item(it))
        m.exec(self.gal.mapToGlobal(pos))

    def reuse(self, g: dict) -> None:
        st = wf.normalize(g.get("settings"))
        self.collect()
        t = st["type"]
        self.st["type"] = t
        self.st["per_type"][t] = st["per_type"][t]
        self.st.update(prompt=st["prompt"], seed=int(g.get("seed") or 0), random_seed=False,
                       batch=st["batch"], runs=1)
        self.load_form()
        self.store_settings()
        self.state.setText(f"Settings of {Path(g['path']).name} loaded (seed {g.get('seed')}).")

    def _remove_item(self, it) -> None:
        g = it.data(Qt.UserRole)
        self.gal.takeItem(self.gal.row(it))
        self.gallery = [x for x in self.gallery if x.get("path") != g.get("path")]
        _write_json(gallery_path(), self.gallery)

    def clear_gallery(self) -> None:
        self.gal.clear()
        self.gallery = []
        _write_json(gallery_path(), self.gallery)

    # =========================================================================== lifecycle
    def showEvent(self, e) -> None:
        super().showEvent(e)
        self._update_where()

    def shutdown(self) -> None:
        """Swale is closing (or the add-on is removed): stop what Swale started."""
        try:
            self.cancel.set()
            if self._download:
                self._download.cancel.set()
            self.store_settings()
        except Exception:  # noqa: BLE001
            pass
        try:
            ImageEngine.listeners.remove(self.b.log.emit)
        except ValueError:
            pass
        ImageEngine.shutdown()
