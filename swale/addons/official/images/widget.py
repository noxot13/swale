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
from swale.ui.widgets import Collapsible, FolderPicker, RawLog, muted, open_folder

from . import config, generate, meta, models, workflows as wf
from .cards import FIELD_MAX, Card, CardArea, Field, TabHeader, guard_wheel, help_label
from .engine import EngineError, ImageEngine

SAMPLERS = ["euler", "euler_ancestral", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_sde", "dpmpp_3m_sde", "er_sde",
            "uni_pc", "ddim", "lcm"]
SCHEDULERS = ["normal", "karras", "exponential", "sgm_uniform", "simple", "beta", "ddim_uniform"]
CLIP_TYPES = ["krea2", "flux", "stable_diffusion", "sd3", "qwen_image", "hidream", "lumina2", "wan", "chroma"]
DTYPES = ["default", "fp8_e4m3fn", "fp8_e4m3fn_fast", "fp8_e5m2"]
THUMB = 150
HIRES_KEYS = ("hires_on", "hires_scale", "hires_denoise", "hires_upscaler", "hires_method", "keep_base")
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
    preview = Signal(bytes)                 # live step preview (JPEG / PNG)


class FileCombo(QComboBox):
    """A model-file dropdown that keeps the stored choice even while the lists aren't loaded, and marks a
    file ComfyUI doesn't have."""

    def __init__(self, none_label: str = "", parent=None):
        super().__init__(parent)
        self.none_label = none_label
        self.setMinimumWidth(220)
        self.setMaxVisibleItems(25)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(18)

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


def relayout(w: QWidget) -> None:
    """Make every layout from ``w`` up re-measure (Qt caches height-for-width answers, so a page that
    got taller would otherwise be squeezed into the old height)."""
    while w is not None:
        if w.layout() is not None:
            w.layout().invalidate()
        w.updateGeometry()
        w = w.parentWidget()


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
        relayout(self)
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
        self._lists_loading = False
        self._viewer = None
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
        self.header = TabHeader("AI Images", "Describe a picture, pick a model, press Generate. Everything runs "
                                "on your own computer with ComfyUI.")
        root.addWidget(self.header)

        # ---- engine (full width)
        c = Card("engine")
        from swale.ui.engine_toggle import EngineToggle
        self.engine_toggle = EngineToggle("image engine (ComfyUI)", start=self._engine_start,
                                          stop=ImageEngine.stop, is_running=ImageEngine.running,
                                          status=ImageEngine.status_text)
        self.engine_toggle.setToolTip("Starts ComfyUI in the background (it loads models into your graphics card "
                                      "when you generate) or stops it to free that memory. Closing Swale always "
                                      "stops a ComfyUI that Swale started.")
        self.engine_toggle.button.clicked.disconnect()
        self.engine_toggle.button.clicked.connect(self.toggle_engine)
        c.add(self.engine_toggle)
        self.where = muted("")
        self.where.setWordWrap(True)
        c.add(self.where)
        row = QHBoxLayout()
        self.btn_change = QPushButton("Change ComfyUI…")
        self.btn_change.setToolTip("Use a different ComfyUI folder, an extra models folder, another port or "
                                   "extra launch options.")
        self.btn_web = QPushButton("Open ComfyUI in browser")
        self.btn_web.setToolTip("ComfyUI's own node editor, for anything this tab doesn't do.")
        self.btn_gpu_again = QPushButton("Try the graphics again")
        self.btn_gpu_again.setToolTip("The graphics test failed when ComfyUI was installed, so pictures are made on "
                                      "the processor. After a driver update, test again here.")
        self.btn_gpu_again.hide()
        self.btn_gpu_again.clicked.connect(self.retry_gpu)
        row.addWidget(self.btn_change)
        row.addWidget(self.btn_web)
        row.addWidget(self.btn_gpu_again)
        row.addStretch(1)
        c.add_layout(row)
        c.add(help_label("Generate starts the engine by itself when it's stopped; it then keeps running "
                         "until you press Stop or close Swale."))
        self.engine_card = c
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

        self.area = CardArea("images", self.s)
        self.header.add_area(self.area)
        root.addWidget(self.area)
        self.cards_by_id: dict[str, Card] = {}
        for card, col, order in ((self._card_model(), 0, 10), (self._card_loras(), 0, 20),
                                 (self._card_prompt(), 1, 30), (self._card_source(), 1, 40),
                                 (self._card_settings(), 0, 50), (self._card_hires(), 0, 60),
                                 (self._card_output(), 1, 70), (self._card_generate(), 1, 80),
                                 (self._card_results(), 1, 90)):
            self.cards_by_id[card.card_id] = card
            self.area.add_card(card, col, order)

        self.raw = RawLog()
        self.raw.box.btn.setText("▸  Show ComfyUI log")
        self.raw.box._title = "Show ComfyUI log"
        root.addWidget(self.raw)
        root.addStretch(1)
        self._refresh_presets()
        guard_wheel(self)

    # ---- the cards (each one self-contained; CardArea decides where it goes)
    def _card_model(self) -> Card:
        c = Card("model", "Model")
        self.type = QComboBox()
        for t in wf.TYPES:
            self.type.addItem(wf.TYPE_LABELS[t], t)
        self.type_help = help_label("")
        c.field("Model type", self.type, self.type_help)
        self.pages = _FitStack()
        # checkpoint
        p, pl = self._page()
        self.ck_model = FileCombo()
        self.ck_vae = FileCombo("Built into the checkpoint (recommended)")
        self.ck_skip = QComboBox()
        for label, v in (("-2 (recommended for Pony / Illustrious)", -2), ("-1 (no skip)", -1), ("Off", 0)):
            self.ck_skip.addItem(label, v)
        pl.addWidget(Field("Checkpoint", self.ck_model, help_label("The model file (.safetensors) from "
                                                                   "models/checkpoints.")))
        pl.addWidget(Field("VAE", self.ck_vae, help_label("Turns the result into a picture. Keep the built-in one "
                                                          "unless colours look washed out - then try sdxl_vae.")))
        pl.addWidget(Field("CLIP skip", self.ck_skip, help_label("Skips the text encoder's last layer. Pony and "
                                                                 "Illustrious are made for -2; SDXL and SD 1.5 "
                                                                 "usually use -1.")))
        self.ck_pred = QComboBox()
        for v in wf.PREDICTIONS:
            self.ck_pred.addItem(wf.PREDICTION_LABELS[v], v)
        self.ck_pred_help = help_label("Most checkpoints are eps. v-prediction models (NoobAI v-pred, some "
                                       "Illustrious / SD 2 models - usually “vpred” in the name) need v-prediction, "
                                       "or pictures come out grey / burnt. Auto reads the file name.")
        pl.addWidget(Field("Prediction", self.ck_pred, self.ck_pred_help))
        self.pages.addWidget(p)
        # diffusion
        p, pl = self._page()
        self.df_model = FileCombo()
        self.df_dtype = QComboBox()
        self.df_clip = FileCombo()
        self.df_clip2 = FileCombo("None (Krea 2 needs only one)")
        self.df_ctype = QComboBox()
        self.df_vae = FileCombo()
        self.df_guid = QDoubleSpinBox()
        self.df_guid.setRange(0.0, 30.0)
        self.df_guid.setSingleStep(0.5)
        pl.addWidget(Field("Diffusion model", self.df_model, help_label("The image model alone, from "
                                                                        "models/diffusion_models (e.g. Krea 2).")))
        pl.addWidget(Field("Weight type", self.df_dtype, help_label("Leave on default. fp8 uses less graphics "
                                                                     "memory at a small quality cost.")))
        pl.addWidget(Field("Text encoder", self.df_clip, help_label("Reads your prompt. Krea 2: "
                                                                    "qwen3vl_4b_fp8_scaled. Flux: clip_l.")))
        pl.addWidget(Field("Second text encoder", self.df_clip2, help_label("Only for models with two, like Flux "
                                                                            "(t5xxl).")))
        pl.addWidget(Field("Text encoder type", self.df_ctype, help_label("Tells ComfyUI which model family the "
                                                                          "encoder belongs to: krea2 for Krea 2, "
                                                                          "flux for Flux.")))
        pl.addWidget(Field("VAE", self.df_vae, help_label("Krea 2 uses qwen_image_vae; Flux uses ae.")))
        self.df_guid_help = help_label("Flux only: how strongly it follows the prompt (3.5 is typical). "
                                       "Keep CFG at 1 with Flux.")
        pl.addWidget(Field("Flux guidance", self.df_guid, self.df_guid_help, max_width=200))
        self.pages.addWidget(p)
        # anima
        p, pl = self._page()
        self.an_model = FileCombo()
        self.an_clip = FileCombo()
        self.an_vae = FileCombo()
        pl.addWidget(Field("Anima model", self.an_model, help_label("From models/diffusion_models. An Anima file "
                                                                    "sitting in models/checkpoints is listed too.")))
        pl.addWidget(Field("Text encoder", self.an_clip, help_label("Anima needs qwen_3_06b_base "
                                                                    "(models/text_encoders).")))
        pl.addWidget(Field("VAE", self.an_vae, help_label("Anima needs qwen_image_vae (models/vae).")))
        self.pages.addWidget(p)
        c.add(self.pages)
        row = QHBoxLayout()
        self.btn_refresh = QPushButton("Refresh lists")
        self.btn_refresh.setToolTip("Read the model folders again (after you added or renamed files).")
        self.btn_getmodels = QPushButton("Get models…")
        self.btn_getmodels.setToolTip("Download a model from a Civitai / civitai.red / Hugging Face link, or a "
                                      "starter model that suits your graphics card - into the right folder.")
        self.show_all = QCheckBox("Show all files")
        self.show_all.setToolTip("The lists only show files that fit each box (judged by name). Tick to list "
                                 "every file in the folder.")
        self.show_all.setChecked(bool(self.s.get("img_show_all_files", False)))
        row.addWidget(self.btn_refresh)
        row.addWidget(self.btn_getmodels)
        row.addWidget(self.show_all)
        c.add_layout(row)
        self.lists_note = help_label("")
        c.add(self.lists_note)
        return c

    @staticmethod
    def _page() -> tuple[QWidget, QVBoxLayout]:
        p = QWidget()
        pl = QVBoxLayout(p)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(2)
        return p, pl

    def _card_loras(self) -> Card:
        lw = QWidget()
        ll = QVBoxLayout(lw)
        ll.setContentsMargins(0, 0, 0, 0)
        self.lora_help = help_label("")
        ll.addWidget(self.lora_help)
        self.lora_rows = [LoraRow(i + 1) for i in range(wf.MAX_LORAS)]
        for r in self.lora_rows:
            r.setMaximumWidth(FIELD_MAX + 180)
            ll.addWidget(r)
        c = Card("loras")
        self.lora_box = Collapsible("LoRAs (optional add-ons for a style or character)", lw, False)
        c.add(self.lora_box)
        return c

    def _card_prompt(self) -> Card:
        c = Card("prompt", "Prompt")
        from PySide6.QtWidgets import QToolButton
        self.btn_snippets = QToolButton()
        self.btn_snippets.setText("Snippets ▾")
        self.btn_snippets.setToolTip("Add a ready-made piece of prompt (quality tags, a look, a negative prompt). "
                                     "Your own snippets: put a snippets.json in Swale's overrides folder.")
        self.btn_snippets.setPopupMode(QToolButton.InstantPopup)
        self.snip_menu = QMenu(self.btn_snippets)
        self.snip_menu.aboutToShow.connect(self._fill_snippets)
        self.btn_snippets.setMenu(self.snip_menu)
        c.head_widget(self.btn_snippets)
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText("Describe the picture, e.g. a cosy cabin by a lake at sunrise, mist, "
                                       "soft light, detailed")
        self.prompt.setMinimumHeight(110)
        c.add(self.prompt)
        lab = QLabel("Negative prompt")
        lab.setStyleSheet("font-weight: 600;")
        c.add(lab)
        self.negative = QPlainTextEdit()
        self.negative.setPlaceholderText("What you don't want (optional)")
        self.negative.setMaximumHeight(70)
        c.add(self.negative)
        self.neg_help = help_label("")
        c.add(self.neg_help)
        return c

    def _card_source(self) -> Card:
        c = Card("source", "Start from a picture (image to image, inpainting)")
        self.mode = QComboBox()
        for m in wf.MODES:
            self.mode.addItem(wf.MODE_LABELS[m], m)
        self.mode_help = help_label("")
        c.field("Start from", self.mode, self.mode_help)
        self.src_box = QWidget()
        sl = QHBoxLayout(self.src_box)
        sl.setContentsMargins(0, 0, 0, 0)
        self.src_thumb = QLabel("No picture chosen")
        self.src_thumb.setFixedSize(156, 156)
        self.src_thumb.setAlignment(Qt.AlignCenter)
        self.src_thumb.setStyleSheet("border: 1px dashed #2f363e; border-radius: 6px; color: #98a2ad;")
        sl.addWidget(self.src_thumb)
        bc = QVBoxLayout()
        self.btn_src_pick = QPushButton("Choose picture…")
        self.btn_src_pick.setToolTip("Pick a picture file to start from.")
        self.btn_src_result = QPushButton("Use selected result")
        self.btn_src_result.setToolTip("Start from the picture selected in Results below.")
        self.btn_paint = QPushButton("Paint area…")
        self.btn_paint.setToolTip("Paint over the part of the picture that should be made again.")
        self.btn_src_clear = QPushButton("Clear")
        self.btn_src_clear.setToolTip("Forget the starting picture (and the painted area).")
        for b in (self.btn_src_pick, self.btn_src_result, self.btn_paint, self.btn_src_clear):
            bc.addWidget(b)
        bc.addStretch(1)
        sl.addLayout(bc)
        self.src_name = help_label("")
        sl.addWidget(self.src_name, 1, Qt.AlignTop)
        c.add(self.src_box)
        self.denoise = QDoubleSpinBox()
        self.denoise.setRange(0.05, 1.0)
        self.denoise.setSingleStep(0.05)
        self.denoise.setDecimals(2)
        self.denoise_help = help_label("")
        self.f_denoise = c.field("Change strength (denoise)", self.denoise, self.denoise_help, max_width=200)
        self.mask_grow = QSpinBox()
        self.mask_grow.setRange(0, 64)
        self.mask_grow.setSuffix(" px")
        self.f_grow = c.field("Blend edge", self.mask_grow,
                              help_label("Grows the painted area a little so the new part blends in. 8 px suits "
                                         "most pictures; 0 = exactly what you painted."), max_width=200)
        return c

    def _card_settings(self) -> Card:
        c = Card("settings", "Settings")
        c.head.addWidget(QLabel("Preset"))
        self.preset = QComboBox()
        self.preset.setMinimumWidth(180)
        self.btn_psave = QPushButton("Save…")
        self.btn_pdel = QPushButton("Delete")
        c.head.addWidget(self.preset)
        c.head.addWidget(self.btn_psave)
        c.head.addWidget(self.btn_pdel)
        c.add(help_label("A preset saves the model type, files, LoRAs, prompts, every setting below and the hires pass."))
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
        szl.addWidget(self.size_preset, 1)
        szl.addWidget(self.width_)
        szl.addWidget(QLabel("×"))
        szl.addWidget(self.height_)
        self.size_help = help_label("")
        self.f_size = c.field("Size", sz, self.size_help)
        g = QGridLayout()              # two short fields side by side
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(18)
        self.steps = QSpinBox()
        self.steps.setRange(1, 150)
        self.cfg = QDoubleSpinBox()
        self.cfg.setRange(0.0, 30.0)
        self.cfg.setSingleStep(0.5)
        self.cfg.setDecimals(1)
        g.addWidget(Field("Steps", self.steps, help_label("How many refining passes. More is slower; past ~30 it "
                                                          "rarely gets better. Anima Turbo needs 8-10."), 200), 0, 0)
        g.addWidget(Field("CFG (prompt strength)", self.cfg,
                          help_label("How strictly the picture follows the prompt. 5-7 for checkpoints; 1 for "
                                     "Krea 2 / Flux / Anima Turbo. Too high looks harsh and over-saturated."), 200),
                    0, 1)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)
        gw = QWidget()
        gw.setLayout(g)
        gw.setMaximumWidth(FIELD_MAX)
        c.add(gw)
        sm = QWidget()
        sml = QHBoxLayout(sm)
        sml.setContentsMargins(0, 0, 0, 0)
        self.sampler = QComboBox()
        self.scheduler = QComboBox()
        sml.addWidget(self.sampler, 1)
        sml.addWidget(QLabel("Scheduler"))
        sml.addWidget(self.scheduler, 1)
        c.field("Sampler", sm, help_label("The method used for each step. The defaults suit this model "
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
        c.field("Seed", sd, help_label("The starting noise. The same seed with the same settings makes "
                                       "the same picture - handy for small tweaks."))
        bt = QWidget()
        btl = QHBoxLayout(bt)
        btl.setContentsMargins(0, 0, 0, 0)
        self.batch = QSpinBox()
        self.batch.setRange(1, 16)
        self.runs = QSpinBox()
        self.runs.setRange(1, 100)
        btl.addWidget(self.batch)
        btl.addSpacing(10)
        btl.addWidget(QLabel("Runs"))
        btl.addWidget(self.runs)
        btl.addStretch(1)
        c.field("Batch size", bt, help_label("Batch = pictures made together in one go (uses more "
                                             "graphics memory). Runs = how many times in a row."))
        row = QHBoxLayout()
        self.btn_reset = QPushButton("Reset to this model type's defaults")
        self.btn_reset.setToolTip("Steps, CFG, sampler, size and negative prompt go back to what suits this model "
                                  "type. Your model file stays picked.")
        row.addWidget(self.btn_reset)
        row.addStretch(1)
        c.add_layout(row)
        return c

    def _card_hires(self) -> Card:
        c = Card("hires", "Hires pass (bigger, sharper pictures)")
        self.hires_on = QCheckBox("Make a bigger, sharper version (hires pass)")
        self.hires_on.setToolTip("After the picture is made, Swale enlarges it and lets the model go over it once "
                                 "more for finer detail.")
        c.add(self.hires_on)
        self.hires_box = QWidget()
        hl = QVBoxLayout(self.hires_box)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(2)
        g = QGridLayout()
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(18)
        self.hires_scale = QDoubleSpinBox()
        self.hires_scale.setRange(1.0, 4.0)
        self.hires_scale.setSingleStep(0.25)
        self.hires_scale.setDecimals(2)
        self.hires_scale.setPrefix("× ")
        self.hires_denoise = QDoubleSpinBox()
        self.hires_denoise.setRange(0.05, 1.0)
        self.hires_denoise.setSingleStep(0.05)
        self.hires_denoise.setDecimals(2)
        self.hires_steps = QSpinBox()
        self.hires_steps.setRange(1, 100)
        g.addWidget(Field("Scale", self.hires_scale, help_label("How much bigger. 1.5 is a good start."), 160), 0, 0)
        g.addWidget(Field("Strength (denoise)", self.hires_denoise,
                          help_label("How much it may change. 0.3-0.45 adds detail; higher changes more."), 160), 0, 1)
        g.addWidget(Field("Steps", self.hires_steps, help_label("Steps for this pass (remembered per model type)."),
                          160), 0, 2)
        for i in range(3):
            g.setColumnStretch(i, 1)
        gw = QWidget()
        gw.setLayout(g)
        gw.setMaximumWidth(FIELD_MAX + 60)
        hl.addWidget(gw)
        self.hires_up = FileCombo("None - plain resize")
        hl.addWidget(Field("Upscale model (optional)", self.hires_up,
                           help_label("A file from ComfyUI's models/upscale_models (e.g. 4x-UltraSharp) gives "
                                      "crisper results than a plain resize.")))
        self.hires_method = QComboBox()
        for m in wf.HIRES_METHODS:
            self.hires_method.addItem(m, m)
        hl.addWidget(Field("Resize method", self.hires_method, help_label("lanczos is the sharpest plain resize."),
                           max_width=200))
        self.keep_base = QCheckBox("Also save the picture from before the hires pass")
        hl.addWidget(self.keep_base)
        self.hires_help = help_label("")
        hl.addWidget(self.hires_help)
        c.add(self.hires_box)
        return c

    def _card_output(self) -> Card:
        c = Card("output", "Save pictures to")
        self.out_dir = FolderPicker(self.s.get("img_out_dir") or default_out_dir())
        c.add(self.out_dir)
        row = QHBoxLayout()
        row.addWidget(QLabel("File names start with"))
        self.prefix = QLineEdit(self.s.get("img_prefix") or "Swale")
        self.prefix.setMaximumWidth(220)
        row.addWidget(self.prefix)
        row.addWidget(help_label("…followed by the date, time and seed. Nothing is ever overwritten."), 1)
        c.add_layout(row)
        return c

    def _card_generate(self) -> Card:
        c = Card("generate")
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
        c.add_layout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        c.add(self.bar)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        self.state.setTextInteractionFlags(Qt.TextSelectableByMouse)
        c.add(self.state)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setFixedHeight(0)
        c.add(self.preview)
        prow = QHBoxLayout()
        self.chk_preview = QCheckBox("Live preview while it works")
        self.chk_preview.setChecked(bool(config.load().get("live_preview", True)))
        self.chk_preview.setToolTip("Shows a small, rough picture of each step. Needs the engine to be started "
                                    "again after switching it on (ComfyUI's --preview-method). Costs a little speed.")
        prow.addWidget(self.chk_preview)
        prow.addStretch(1)
        prow.addWidget(help_label("Ctrl+Enter generates too."))
        c.add_layout(prow)
        return c

    def _card_results(self) -> Card:
        c = Card("results", "Results")
        self.btn_load_meta = QPushButton("Load settings from a picture…")
        self.btn_load_meta.setToolTip("Pick a picture Swale made (even an old or moved one) to put its prompt, seed "
                                      "and settings back into the form.")
        self.btn_open_out = QPushButton("Open folder")
        self.btn_clear_gal = QPushButton("Clear list")
        self.btn_clear_gal.setToolTip("Empties this list. The picture files stay in their folder.")
        c.head.addWidget(self.btn_load_meta)
        c.head.addWidget(self.btn_open_out)
        c.head.addWidget(self.btn_clear_gal)
        self.gal = QListWidget()
        self.gal.setViewMode(QListView.IconMode)
        self.gal.setIconSize(QSize(THUMB, THUMB))
        self.gal.setGridSize(QSize(THUMB + 16, THUMB + 16))
        self.gal.setResizeMode(QListView.Adjust)
        self.gal.setMovement(QListView.Static)
        self.gal.setSelectionMode(QAbstractItemView.SingleSelection)
        self.gal.setMinimumHeight(THUMB * 2 + 50)
        self.gal.setContextMenuPolicy(Qt.CustomContextMenu)
        c.add(self.gal)
        c.add(help_label("Double-click a picture to view it in Swale. Right-click to open it in another app, "
                         "reuse its settings, start a new picture from it or copy its seed."))
        return c

    def _wire(self) -> None:
        self.type.currentIndexChanged.connect(self._type_changed)
        self.btn_refresh.clicked.connect(lambda: self.refresh_lists(force=True))
        self.btn_getmodels.clicked.connect(lambda: self.open_get_models())
        self.show_all.toggled.connect(self._show_all_toggled)
        self.chk_preview.toggled.connect(self._preview_toggled)
        self.ck_pred.currentIndexChanged.connect(self._update_hints)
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
        self.gal.itemDoubleClicked.connect(self.open_viewer)
        self.btn_load_meta.clicked.connect(self._load_meta_dialog)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.btn_src_pick.clicked.connect(self._pick_source)
        self.btn_src_result.clicked.connect(self._source_from_selected)
        self.btn_paint.clicked.connect(self.paint_mask)
        self.btn_src_clear.clicked.connect(self.clear_source)
        self.hires_on.toggled.connect(self._update_hints)
        self.hires_scale.valueChanged.connect(self._update_hints)
        self.hires_up.currentIndexChanged.connect(self._update_hints)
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
        self.df_ctype.currentIndexChanged.connect(self._refilter)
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
        b.preview.connect(self._on_preview)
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
                self.ck_pred.setCurrentIndex(max(0, self.ck_pred.findData(p.get("prediction") or "auto")))
            if t == "diffusion":
                self.df_guid.setValue(float(p.get("guidance", 3.5)))
            self.mode.setCurrentIndex(max(0, self.mode.findData(st.get("mode", "txt2img"))))
            self.mask_grow.setValue(int(st.get("mask_grow", 8)))
            self._show_denoise()
            self.hires_on.setChecked(bool(st.get("hires_on")))
            self.hires_scale.setValue(float(st.get("hires_scale", 1.5)))
            self.hires_denoise.setValue(float(st.get("hires_denoise", 0.35)))
            self.hires_steps.setValue(int(p.get("hires_steps") or wf.DEFAULTS[t]["hires_steps"]))
            self._fill_combo(self.hires_method, wf.HIRES_METHODS, st.get("hires_method") or "lanczos")
            self.keep_base.setChecked(bool(st.get("keep_base", True)))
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
        self._update_source()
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

    def _files(self, folder: str, role: str = "", clip_type: str = ""):
        if not self.info:
            return None
        names = wf.diffusion_files(self.info) if folder == "diffusion_models" else wf.file_list(self.info, folder)
        if role and not self.show_all.isChecked():
            names = wf.filter_files(names, self.t, role, clip_type)
        return names

    def _show_all_toggled(self, on: bool) -> None:
        self.s.set("img_show_all_files", bool(on))
        self._refilter()

    def _refilter(self, *_):
        if self._loading:
            return
        self.collect()
        self._loading = True
        try:
            self._fill_files()
        finally:
            self._loading = False

    def _fill_files(self) -> None:
        t = self.t
        p = self.st["per_type"][t]
        ctype = p.get("clip_type") or "krea2"
        if t == "checkpoint":
            self.ck_model.fill(self._files("checkpoints", "model"), p["model"])
            self.ck_vae.fill(self._files("vae", "vae"), p.get("vae", ""))
        elif t == "diffusion":
            self.df_model.fill(self._files("diffusion_models", "model"), p["model"])
            self._fill_combo(self.df_dtype, self._opts("UNETLoader", "weight_dtype", DTYPES), p.get("weight_dtype") or "default")
            self.df_clip.fill(self._files("text_encoders", "clip", ctype), p.get("clip", ""))
            self.df_clip2.fill(self._files("text_encoders", "clip", ctype), p.get("clip2", ""))
            types = self._opts("CLIPLoader", "type", CLIP_TYPES)
            types = types + [x for x in (wf.combo(self.info, "DualCLIPLoader", "type") or []) if x not in types] \
                if self.info else types
            self._fill_combo(self.df_ctype, types, p.get("clip_type") or "krea2")
            self.df_vae.fill(self._files("vae", "vae", ctype), p.get("vae", ""))
        else:
            an = wf.anima_models(self.info) if self.info else None
            if an is not None and not self.show_all.isChecked():
                an = wf.filter_files(an, "anima", "model")
            self.an_model.fill(an, p["model"],
                               labels=lambda o: (wf.strip_prefix(o) + "  (in checkpoints)") if o.startswith(wf.CKPT_PREFIX) else o)
            self.an_clip.fill(self._files("text_encoders", "clip"), p.get("clip", ""))
            self.an_vae.fill(self._files("vae", "vae"), p.get("vae", ""))
        self.hires_up.fill(self._files("upscale_models"), self.st.get("hires_upscaler", ""))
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
        st["mode"] = self.mode.currentData() or "txt2img"
        shown = getattr(self, "_shown_mode", st["mode"])
        if shown == "inpaint":
            st["inpaint_denoise"] = round(self.denoise.value(), 2)
        elif shown == "img2img":
            st["i2i_denoise"] = round(self.denoise.value(), 2)
        st["mask_grow"] = self.mask_grow.value()
        st["hires_on"] = self.hires_on.isChecked()
        st["hires_scale"] = round(self.hires_scale.value(), 2)
        st["hires_denoise"] = round(self.hires_denoise.value(), 2)
        st["hires_upscaler"] = self.hires_up.value()
        st["hires_method"] = self.hires_method.currentData() or "lanczos"
        st["keep_base"] = self.keep_base.isChecked()
        p["hires_steps"] = self.hires_steps.value()
        if t == "checkpoint":
            p["model"], p["vae"] = self.ck_model.value(), self.ck_vae.value()
            p["clip_skip"] = int(self.ck_skip.currentData())
            p["prediction"] = self.ck_pred.currentData() or "auto"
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
        on = self.hires_on.isChecked()
        self.hires_box.setEnabled(on)
        if on:
            bw, bh = self._base_size()
            w, h = wf.hires_size(bw, bh, self.hires_scale.value())
            how = "upscale model, then resized" if self.hires_up.value() else "plain resize"
            self.hires_help.setText(f"Final size about {w} × {h} ({how}, then re-made at the strength above). "
                                    "Needs more graphics memory and time.")
        else:
            self.hires_help.setText("Off - pictures are saved at the size above.")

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
        cpu = ""
        if inst.kind == "private" and cfg.get("cpu_fallback"):
            cpu = ("\nRunning on the processor: the graphics test failed"
                   + (f" ({cfg['gpu_test']})" if cfg.get("gpu_test") else "") + ".")
        elif inst.kind == "private" and (cfg.get("env") or {}).get("HSA_OVERRIDE_GFX_VERSION"):
            cpu = f"\nBuilt-in AMD graphics, run as {cfg['env']['HSA_OVERRIDE_GFX_VERSION']} (HSA_OVERRIDE_GFX_VERSION)."
        self.btn_gpu_again.setVisible(inst.kind == "private" and bool(cfg.get("cpu_fallback")))
        self.where.setText(f"ComfyUI: {where}{extra}{cpu}")
        why = config.problem()
        if why:
            self.where.setText(self.where.text() + f"\n⚠ {why}")

    def retry_gpu(self) -> None:
        from . import private
        self.state.setText("Testing the graphics…")
        self.btn_gpu_again.setEnabled(False)

        def work():
            ok, why = private.gpu_test(config.load().get("env"))
            self.b.log.emit(f"[graphics test] {'OK' if ok else 'failed'}: {why}")
            if ok:
                config.update(cpu_fallback=False, gpu_test="")
            QTimer.singleShot(0, self, lambda: self._gpu_tested(ok, why))
        threading.Thread(target=work, daemon=True).start()

    def _gpu_tested(self, ok: bool, why: str) -> None:
        self.btn_gpu_again.setEnabled(True)
        self.state.setText(f"✔ The graphics work ({why}) - restart the image engine to use them." if ok else
                           f"⚠ Still doesn't work: {why}")
        self._update_where()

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
        self._lists_loading = True
        self._update_gen_button()

        def work():
            try:
                info = ImageEngine.object_info(refresh=True)
                fp = ImageEngine.folder_paths(refresh=True)
                self.b.lists.emit(info, fp)
            except Exception as e:  # noqa: BLE001
                self.b.lists.emit(None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_lists(self, info, fp) -> None:
        self._lists_loading = False
        self._update_gen_button()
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
        if self.info and models.fill_picks(self.st, self.info):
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
    def _update_gen_button(self) -> None:
        """Generate is only pressable when it can work: not busy, no download, model lists not half-read."""
        ok = not self.busy and not self._download and not self._lists_loading
        self.btn_gen.setEnabled(ok)
        self.btn_gen.setToolTip("" if ok or self.busy else "Reading the model lists from ComfyUI - one moment…")

    def generate(self) -> None:
        if self.busy:
            return
        if self._lists_loading:
            self.state.setText("Still reading the model lists from ComfyUI - Generate works in a moment.")
            return
        self.store_settings()                  # what the form shows right now is what gets made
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
                # the lists may have arrived only now (engine just started): fill picks that are still
                # empty the same way the form does, so the first Generate never says "pick a model"
                models.fill_picks(settings, info, only_empty=True)
                miss = models.missing_files(settings, info)
                if miss:
                    for m in miss:
                        d = models.first_dir(m["folder"], fp)
                        m["dir"] = str(d) if d else ""
                    self.b.missing.emit(miss)
                    return
                res = generate.run(ImageEngine.client(), settings, info, out, prefix, self.b.progress.emit,
                                   self.b.image.emit, self.cancel,
                                   self.b.preview.emit if self.chk_preview.isChecked() else None)
                self._bases_saved = sum(1 for r in res if r.kind == "base")
                self.b.done.emit(len(res) - self._bases_saved)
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
        self._update_gen_button()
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
        entry = {"path": res.path, "seed": res.seed, "settings": res.settings, "created": res.created,
                 "kind": getattr(res, "kind", "final")}
        self.gallery.append(entry)
        self.gallery = self.gallery[-GALLERY_MAX:]
        _write_json(gallery_path(), self.gallery)
        self._add_thumb(entry, front=True)

    def _on_preview(self, data: bytes) -> None:
        if not self.busy or not self.chk_preview.isChecked():
            return
        pm = QPixmap()
        if pm.loadFromData(data):
            self.preview.setFixedHeight(220)
            self.preview.setPixmap(pm.scaled(QSize(320, 220), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _hide_preview(self) -> None:
        self.preview.clear()
        self.preview.setFixedHeight(0)

    def _preview_toggled(self, on: bool) -> None:
        config.update(live_preview=bool(on))
        if not on:
            self._hide_preview()
        elif ImageEngine.running():
            self.state.setText("Live preview is used after the image engine starts again (Stop, then Start).")

    # ---- prompt snippets
    def snippets(self) -> list[dict]:
        """Built-in / online snippets, then your own (<overrides>/snippets.json: [{name, text, kind, where}])."""
        out = []
        try:
            from swale.core import remote
            out += [x for x in (remote.get("snippets", []) or []) if isinstance(x, dict) and x.get("text")]
        except Exception:  # noqa: BLE001
            pass
        try:
            from swale.paths import overrides_dir
            own = json.loads((overrides_dir() / "snippets.json").read_text(encoding="utf-8"))
            out += [dict(x, own=True) for x in own if isinstance(x, dict) and x.get("text")]
        except (OSError, ValueError, TypeError):
            pass
        return out

    def _fill_snippets(self) -> None:
        m = self.snip_menu
        m.clear()
        items = self.snippets()
        for kind, title in (("prompt", "Add to the prompt"), ("negative", "Negative prompt")):
            group = [x for x in items if (x.get("kind") or "prompt") == kind]
            if not group:
                continue
            m.addSection(title)
            for x in group:
                a = m.addAction(("★ " if x.get("own") else "") + str(x.get("name") or x["text"][:30]))
                a.setToolTip(x["text"])
                a.triggered.connect(lambda _=False, x=x: self.insert_snippet(x))
        m.addSeparator()
        a = m.addAction("Your own snippets…")
        a.triggered.connect(self._own_snippets)

    def insert_snippet(self, x: dict) -> None:
        box = self.negative if (x.get("kind") or "prompt") == "negative" else self.prompt
        cur = box.toPlainText()
        text = str(x["text"])
        if text.strip(" ,") and text.strip(" ,") in cur:
            return                                         # already there
        if x.get("where") == "start" and box is self.prompt:
            new = text + cur.lstrip()
        elif not cur.strip():
            new = text.lstrip(", ")
        else:
            new = cur.rstrip(" ,\n") + ", " + text.lstrip(", ")
        box.setPlainText(new)

    def _own_snippets(self) -> None:
        from swale.paths import overrides_dir
        p = overrides_dir() / "snippets.json"
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps([{"name": "My style", "kind": "prompt", "text": ", my favourite look"},
                                     {"name": "My negative", "kind": "negative", "text": "text, logo"}],
                                    indent=2), encoding="utf-8")
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    # ---- get models
    def open_get_models(self, start_tab: int = 0):
        from .getmodels_dialog import GetModelsDialog
        d = GetModelsDialog(self, self.fpaths, start_tab)
        d.use_model.connect(self.use_model)
        d.downloaded.connect(lambda: self.refresh_lists())
        d.show()
        self._getmodels = d
        return d

    def use_model(self, t: str, settings: dict) -> None:
        """Pick a model the Get models window just fetched (with its recommended settings)."""
        if t not in wf.TYPES:
            return
        self.collect()
        p = self.st["per_type"][t]
        for k, v in (settings or {}).items():
            if k in p or k in ("model", "clip", "clip2", "vae", "clip_type", "guidance", "weight_dtype"):
                p[k] = v
        self.st["type"] = t
        self.load_form()
        self.store_settings()
        self.state.setText(f"Picked {settings.get('model', '')} - press Generate.")

    def _on_done(self, n: int) -> None:
        self._set_busy(False)
        self._hide_preview()
        self.engine_toggle.refresh()
        b = getattr(self, "_bases_saved", 0)
        extra = f" (+{b} from before the hires pass)" if b else ""
        self.state.setText(f"✔ Saved {n} picture{'s' if n != 1 else ''}{extra} to "
                           f"{self.out_dir.path() or default_out_dir()}")
        self._update_source()
        try:     # a finished picture proves an add-on update works (its backup can go later)
            from swale.core.components import note_success
            note_success("addon-images")
        except Exception:  # noqa: BLE001
            pass

    def _on_failed(self, msg: str, hint: str) -> None:
        self._set_busy(False)
        self._hide_preview()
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
        fetchable = [m for m in miss if m.get("url") and m.get("dir")]
        if len(fetchable) > 1:
            acts.append((f"Download all {len(fetchable)} for me", lambda: self.download_files(fetchable)))
        if first.get("url"):
            acts.append(("Open download page", lambda: QDesktopServices.openUrl(QUrl(first["url"]))))
            if first.get("dir") and len(fetchable) <= 1:
                acts.append(("Download it for me", lambda: self.download_file(first)))
        if first.get("dir"):
            acts.append(("Open folder", lambda: open_folder(first["dir"])))
        acts.append(("Refresh lists", lambda: self.refresh_lists(force=True)))
        self._banner_kind = "missing"
        self.show_banner("<br><br>".join(lines) + "<br><br>Swale never downloads models on its own. After adding "
                         "the file, press Refresh lists and Generate again.", acts)

    def download_files(self, items: list[dict]) -> None:
        """Download several missing files one after another (asks once)."""
        if self._download or not items:
            return
        from . import getmodels as gm
        lines = "\n".join(f"  {m['name']}{' (' + m['size'] + ')' if m.get('size') else ''} → {m['dir']}" for m in items)
        if QMessageBox.question(self, "AI Images", f"Download these files?\n\n{lines}") != QMessageBox.Yes:
            return
        queue = list(items)
        self._dl_queue = queue[1:]
        self._start_download(queue[0])

    def _start_download(self, m: dict) -> None:
        from . import getmodels as gm
        dest = Path(m["dir"]) / Path(m["name"]).name
        self._download = gm.Download(m["url"], dest, int(m.get("bytes") or 0))
        self.bar.show()
        self.bar.setValue(0)
        self._update_gen_button()
        self.btn_cancel.setEnabled(True)
        self.btn_cancel.clicked.disconnect()
        self.btn_cancel.clicked.connect(lambda: self._download and self._download.cancel.set())
        left = len(getattr(self, "_dl_queue", []) or [])
        self.state.setText(f"Downloading {m['name']}…" + (f" ({left} more after this)" if left else ""))

        def work():
            try:
                p = self._download.run(lambda n, t: self.b.dl_progress.emit(n, t))
                self.b.dl_done.emit(str(p), "")
            except Exception as e:  # noqa: BLE001
                self.b.dl_done.emit("", str(e))
        threading.Thread(target=work, daemon=True).start()

    def download_file(self, m: dict) -> None:
        if self._download:
            return
        dest = Path(m["dir"]) / Path(m["name"]).name
        r = QMessageBox.question(self, "AI Images", f"Download {m['name']}{' (' + m['size'] + ')' if m.get('size') else ''}"
                                 f"\nfrom {m['url']}\ninto {dest.parent}?")
        if r != QMessageBox.Yes:
            return
        self._dl_queue = []
        self._start_download(m)

    def _dl_progress(self, n: int, t: int) -> None:
        if t:
            self.bar.setValue(int(1000 * n / t))
        self.state.setText(f"Downloading… {n / 1e6:.0f}" + (f" of {t / 1e6:.0f} MB" if t else " MB"))

    def _dl_done(self, path: str, err: str) -> None:
        self._download = None
        self.bar.hide()
        self._update_gen_button()
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.disconnect()
        self.btn_cancel.clicked.connect(self.cancel_job)
        if err:
            self._dl_queue = []
            self.state.setText(f"⚠ {err}")
            return
        queue = getattr(self, "_dl_queue", []) or []
        if queue:
            nxt = queue.pop(0)
            self._start_download(nxt)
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
                              "values": st["per_type"][st["type"]],
                              **{k: st[k] for k in HIRES_KEYS}}
        _write_json(presets_path(), self.presets)
        self._refresh_presets(name)

    def apply_preset(self, name: str) -> None:
        pr = self.presets.get(name or "")
        if not pr:
            return
        self.collect()
        t = pr.get("type") if pr.get("type") in wf.TYPES else "checkpoint"
        self.st["type"] = t
        for k in ("prompt", "seed", "random_seed", "batch", "runs") + HIRES_KEYS:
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

    # =========================================================================== start from (img2img / inpaint)
    def _show_denoise(self) -> None:
        m = self.st.get("mode", "txt2img")
        self._shown_mode = m
        self.denoise.blockSignals(True)
        self.denoise.setValue(float(self.st.get("inpaint_denoise" if m == "inpaint" else "i2i_denoise",
                                                0.85 if m == "inpaint" else 0.6)))
        self.denoise.blockSignals(False)

    def _mode_changed(self, _i: int) -> None:
        if self._loading:
            return
        self.collect()                                   # keeps the denoise of the mode shown so far
        self.st["mode"] = self.mode.currentData() or "txt2img"
        self._show_denoise()
        self._update_source()
        self._update_hints()
        self.store_settings()

    def _base_size(self) -> tuple[int, int]:
        m = self.mode.currentData() or "txt2img"
        path = self.st.get("init_image") or ""
        if m != "txt2img" and path:
            from PySide6.QtGui import QImageReader
            sz = QImageReader(path).size()
            if sz.isValid() and sz.width() > 0:
                return wf.fit_size(sz.width(), sz.height())
        return wf.snap(self.width_.value(), 8), wf.snap(self.height_.value(), 8)

    def _update_source(self) -> None:
        m = self.mode.currentData() or "txt2img"
        path = self.st.get("init_image") or ""
        have = bool(path) and Path(path).exists()
        on = m != "txt2img"
        self.src_box.setVisible(on)
        self.f_denoise.setVisible(on)
        self.f_grow.setVisible(m == "inpaint")
        self.btn_paint.setVisible(m == "inpaint")
        self.btn_paint.setEnabled(have)
        self.btn_src_clear.setEnabled(bool(path))
        self.btn_src_result.setEnabled(self.gal.currentItem() is not None or self.gal.count() > 0)
        if m == "txt2img":
            self.mode_help.setText("A brand-new picture from your prompt. Choose a picture here to change an "
                                   "existing one instead.")
        elif m == "img2img":
            self.mode_help.setText("Makes a new picture that keeps the look and layout of your picture. Works with "
                                   "every model type.")
            self.denoise_help.setText("0.3-0.5 keeps it close to your picture; 0.6-0.8 changes more; 1.0 ignores "
                                      "it. The prompt still matters - describe what should be there.")
        else:
            self.mode_help.setText("Only the part you paint is made again; the rest of the picture stays exactly "
                                   "as it is. Works with every model type (normal checkpoints, Krea 2 / Flux "
                                   "and Anima).")
            self.denoise_help.setText("How much the painted part may change. 0.75-1.0 for something new there; "
                                      "0.4-0.6 to just fix it up. Describe the painted part in the prompt.")
        if on:
            if have:
                w, h = self._base_size()
                if m == "inpaint":
                    from .painter import mask_preview
                    pm = mask_preview(path, self.st.get("mask_image") or "", 150)
                    painted = bool(self.st.get("mask_image")) and Path(self.st["mask_image"]).exists()
                    note = "" if painted else "\n\n⚠ Nothing painted yet - press Paint area…"
                else:
                    pm = QPixmap(path).scaled(150, 150, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    note = ""
                self.src_thumb.setPixmap(pm)
                self.src_name.setText(f"{Path(path).name}\nWorks at {w} × {h} (the Size setting isn't used; "
                                      f"pictures bigger than {wf.MAX_SIDE} are shrunk).{note}")
            else:
                self.src_thumb.setPixmap(QPixmap())
                self.src_thumb.setText("No picture chosen")
                self.src_name.setText(f"⚠ Can't find {path}" if path else
                                      "Choose a picture file, or select one in Results and press Use selected "
                                      "result.")
        self.f_size.setEnabled(not on)

    def set_source(self, path: str, mode: str | None = None) -> None:
        """Start from this picture (keeps image to image / inpainting, or switches to ``mode``)."""
        self.collect()
        if path != self.st.get("init_image"):
            self.st["mask_image"] = ""
        self.st["init_image"] = path
        if mode:
            self.st["mode"] = mode
        elif self.st.get("mode") == "txt2img":
            self.st["mode"] = "img2img"
        self.load_form()
        self.store_settings()
        self.state.setText(f"Starting picture: {Path(path).name}")

    def _pick_source(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        start = str(Path(self.st.get("init_image") or self.out_dir.path() or default_out_dir()).parent
                    if self.st.get("init_image") else (self.out_dir.path() or default_out_dir()))
        path, _ = QFileDialog.getOpenFileName(self, "Choose a starting picture", start,
                                              "Pictures (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.set_source(path)

    def _source_from_selected(self) -> None:
        it = self.gal.currentItem() or (self.gal.item(0) if self.gal.count() else None)
        if it is None:
            self.state.setText("Select a picture in Results first.")
            return
        self.set_source(it.data(Qt.UserRole)["path"])

    def clear_source(self) -> None:
        self.collect()
        self.st["init_image"] = ""
        self.st["mask_image"] = ""
        self.load_form()
        self.store_settings()

    def paint_mask(self) -> None:
        from .painter import MaskPainter
        path = self.st.get("init_image") or ""
        if not path or not Path(path).exists():
            self.state.setText("Choose a starting picture first.")
            return
        d = MaskPainter(path, self.st.get("mask_image") or "", self)
        self._painter = d                   # (tests reach it here)
        if d.exec() == MaskPainter.Accepted and d.saved_path:
            self.set_mask(d.saved_path)

    def set_mask(self, mask_path: str) -> None:
        self.collect()
        self.st["mask_image"] = mask_path
        self.st["mode"] = "inpaint"
        self.load_form()
        self.store_settings()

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
        base = "\n(before the hires pass)" if g.get("kind") == "base" else ""
        it.setToolTip(f"{Path(g['path']).name}{base}\nSeed {g.get('seed')}\n{wf.TYPE_LABELS.get(t, t)}: {model}\n\n"
                      f"{(st.get('prompt') or '')[:300]}\n\nDouble-click to view.")
        it.setData(Qt.UserRole, g)
        if front:
            self.gal.insertItem(0, it)
            while self.gal.count() > GALLERY_MAX:       # same cap as the saved gallery (oldest go)
                old = self.gal.takeItem(self.gal.count() - 1)
                del old
        else:
            self.gal.addItem(it)

    @staticmethod
    def _open_file(path: str) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _gal_menu(self, pos) -> None:
        it = self.gal.itemAt(pos)
        if not it:
            return
        self.gal_menu(it).exec(self.gal.mapToGlobal(pos))

    def gal_menu(self, it) -> QMenu:
        """The right-click menu of one result."""
        g = it.data(Qt.UserRole)
        m = QMenu(self)
        m.addAction("View in Swale", lambda: self.open_viewer(it))
        m.addAction("Open in other app", lambda: self._open_file(g["path"]))
        m.addAction("Open its folder", lambda: open_folder(str(Path(g["path"]).parent)))
        m.addSeparator()
        m.addAction("Reuse settings", lambda: self.reuse(g))
        m.addAction("Use as starting picture", lambda: self.set_source(g["path"]))
        m.addAction("Inpaint (paint an area to change)…", lambda: (self.set_source(g["path"], "inpaint"),
                                                                     self.paint_mask()))
        m.addAction(f"Copy seed ({g.get('seed')})", lambda: QApplication.clipboard().setText(str(g.get("seed"))))
        m.addSeparator()
        m.addAction("Remove from this list", lambda: self._remove_item(it))
        return m

    def gallery_entries(self) -> list[dict]:
        """The Results list in the order shown (newest first)."""
        return [self.gal.item(i).data(Qt.UserRole) for i in range(self.gal.count())]

    def open_viewer(self, it=None) -> None:
        from .viewer import ImageViewer
        if it is None or isinstance(it, bool):
            it = self.gal.currentItem() or (self.gal.item(0) if self.gal.count() else None)
        if it is None:
            return
        entries = self.gallery_entries()
        i = self.gal.row(it)
        if self._viewer is not None:
            self._viewer.close()
        v = ImageViewer(entries, i, self)
        v.reuse.connect(self.reuse)
        v.use_as_start.connect(lambda g: self.set_source(g["path"]))
        v.setAttribute(Qt.WA_DeleteOnClose)
        v.destroyed.connect(lambda *_: setattr(self, "_viewer", None))
        self._viewer = v
        v.show()

    def _load_meta_dialog(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "Load settings from a picture", self.out_dir.path() or
                                              default_out_dir(), "Pictures (*.png)")
        if path:
            self.reuse_file(path)

    def reuse_file(self, path: str) -> bool:
        m = meta.read(path)
        if not m or not isinstance(m.get("settings"), dict):
            self.state.setText(f"⚠ {Path(path).name} has no Swale settings stored in it (only pictures Swale "
                               "made from this version on carry them).")
            return False
        self.reuse({"path": path, "seed": m.get("seed"), "settings": m["settings"]})
        return True

    def reuse(self, g: dict) -> None:
        """Put a finished picture's prompt, negative prompt, seed and every setting back into the form."""
        from .viewer import settings_of
        raw = settings_of(g)
        if not raw:
            self.state.setText(f"⚠ No settings stored for {Path(g.get('path', '')).name}.")
            return
        st = wf.normalize(raw)
        self.collect()
        t = st["type"]
        self.st["type"] = t
        self.st["per_type"][t] = st["per_type"][t]
        seed = g.get("seed") if g.get("seed") is not None else st.get("seed")
        self.st.update(prompt=st["prompt"], seed=int(seed or 0), random_seed=False, batch=st["batch"], runs=1)
        for k in HIRES_KEYS + ("i2i_denoise", "inpaint_denoise", "mask_grow"):
            self.st[k] = st[k]
        src = st.get("init_image") or ""
        if st["mode"] != "txt2img" and src and Path(src).exists() and \
                (st["mode"] != "inpaint" or Path(st.get("mask_image") or "").exists()):
            self.st.update(mode=st["mode"], init_image=src, mask_image=st.get("mask_image") or "")
        else:
            self.st["mode"] = "txt2img"
        self.load_form()
        self.store_settings()
        self.state.setText(f"Settings of {Path(g.get('path', '')).name} loaded (seed {seed}).")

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
