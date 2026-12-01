"""Get models window: a link (Civitai, civitai.red, Hugging Face), starter models by graphics
memory, and your keys. Nothing is downloaded until you press Download."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QProgressBar, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget)

from swale.ui.widgets import muted, open_folder, primary

from . import getmodels as gm
from .cards import help_label

FOLDERS = ["checkpoints", "diffusion_models", "loras", "text_encoders", "vae", "upscale_models", "embeddings",
           "controlnet"]


class _Bridge(QObject):
    looked = Signal(object, str)                  # result | None, error
    progress = Signal(str, int, int, int, int)    # name, done, total, index, count
    finished = Signal(list, str)                  # paths, error
    gpu = Signal(object)


class GetModelsDialog(QDialog):
    """``use_model(type, settings)`` fires when a downloaded model should be picked in the tab."""
    use_model = Signal(str, dict)
    downloaded = Signal()

    def __init__(self, parent=None, folder_paths: dict | None = None, start_tab: int = 0, detect_gpu=None):
        super().__init__(parent)
        self.setWindowTitle("Get models")
        self.resize(760, 620)
        self.fpaths = folder_paths or {}
        self.b = _Bridge()
        self.result: dict | None = None
        self.jobs: list[gm.Download] = []
        self.cancel = threading.Event()
        self.busy = False
        self._after: tuple[str, dict] | None = None
        lay = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._link_page(), "From a link")
        self.tabs.addTab(self._starter_page(), "Starter models")
        self.tabs.addTab(self._keys_page(), "Keys")
        lay.addWidget(self.tabs, 1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        lay.addWidget(self.bar)
        self.state = muted("")
        self.state.setWordWrap(True)
        lay.addWidget(self.state)
        bb = QDialogButtonBox()
        self.btn_cancel = bb.addButton("Cancel download", QDialogButtonBox.ActionRole)
        self.btn_cancel.hide()
        self.btn_cancel.clicked.connect(self.cancel_downloads)
        bb.addButton(QDialogButtonBox.Close).clicked.connect(self.close)
        lay.addWidget(bb)
        self.b.looked.connect(self._looked)
        self.b.progress.connect(self._progress)
        self.b.finished.connect(self._finished)
        self.b.gpu.connect(self._gpu_found)
        self.tabs.setCurrentIndex(start_tab)
        threading.Thread(target=lambda: self.b.gpu.emit(self._detect(detect_gpu)), daemon=True).start()

    # ---- link ------------------------------------------------------------------------------------
    def _link_page(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.addWidget(help_label("Paste a model page from Civitai (civitai.com or civitai.red) or Hugging Face, or "
                               "a direct link to a .safetensors / .gguf file. Swale reads what it is, puts it in the "
                               "right models folder, and offers the text encoder / VAE it needs."))
        row = QHBoxLayout()
        self.link = QLineEdit()
        self.link.setPlaceholderText("https://civitai.com/models/…  or  https://huggingface.co/…")
        self.btn_paste = QPushButton("Paste")
        self.btn_look = primary("Look up")
        row.addWidget(self.link, 1)
        row.addWidget(self.btn_paste)
        row.addWidget(self.btn_look)
        l.addLayout(row)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setOpenExternalLinks(True)
        self.info.setTextInteractionFlags(Qt.TextBrowserInteraction)
        l.addWidget(self.info)
        self.file = QComboBox()
        self.file.setEnabled(False)
        l.addWidget(QLabel("File"))
        l.addWidget(self.file)
        frow = QHBoxLayout()
        self.folder = QComboBox()
        self.folder.addItems(FOLDERS)
        self.folder.setEnabled(False)
        self.where = muted("")
        self.where.setWordWrap(True)
        frow.addWidget(QLabel("Put it in models/"))
        frow.addWidget(self.folder)
        frow.addWidget(self.where, 1)
        l.addLayout(frow)
        self.comp_box = QWidget()
        self.comp_lay = QVBoxLayout(self.comp_box)
        self.comp_lay.setContentsMargins(0, 0, 0, 0)
        l.addWidget(self.comp_box)
        self.comp_checks: list[tuple[QCheckBox, dict]] = []
        drow = QHBoxLayout()
        drow.addStretch(1)
        self.btn_dl = primary("Download")
        self.btn_dl.setEnabled(False)
        drow.addWidget(self.btn_dl)
        l.addLayout(drow)
        l.addStretch(1)
        self.btn_paste.clicked.connect(lambda: self.link.setText(QGuiApplication.clipboard().text().strip()))
        self.btn_look.clicked.connect(self.look_up)
        self.link.returnPressed.connect(self.look_up)
        self.file.currentIndexChanged.connect(self._file_changed)
        self.folder.currentIndexChanged.connect(self._update_where)
        self.btn_dl.clicked.connect(self.download_link)
        return w

    def look_up(self, fetch=None) -> None:
        link = gm.parse_link(self.link.text())
        if not link.get("site"):
            self.info.setText("⚠ " + link.get("error", ""))
            return
        self.info.setText("Looking it up…")
        self.btn_look.setEnabled(False)

        def work():
            try:
                self.b.looked.emit(gm.lookup(link, **({"fetch": fetch} if fetch else {})), "")
            except Exception as e:  # noqa: BLE001
                self.b.looked.emit(None, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _looked(self, res, err: str) -> None:
        self.btn_look.setEnabled(True)
        self.result = res
        self.file.clear()
        if res is None:
            self.info.setText(f"⚠ {err}")
            self.btn_dl.setEnabled(False)
            return
        if not res["files"]:
            self.info.setText(f"<b>{res['title']}</b><br>⚠ No model files found there.")
            self.btn_dl.setEnabled(False)
            return
        bits = [x for x in (res.get("kind"), res.get("base")) if x]
        nsfw = " · <span style='color:#e0a050'>mature</span>" if res.get("nsfw") else ""
        self.info.setText(f"<b>{res['title']}</b>{' · ' + ' · '.join(bits) if bits else ''}{nsfw}"
                          f"<br><a href='{res['page']}'>{res['page']}</a>")
        for f in res["files"]:
            label = f"{f['name']}" + (f"  ·  {gm.human(f['size'])}" if f.get("size") else "") + \
                (f"  ·  {f['note']}" if f.get("note") and f["note"] != f["name"] else "")
            self.file.addItem(label, f)
        self.file.setEnabled(True)
        self.folder.setEnabled(True)
        self.btn_dl.setEnabled(True)
        self._file_changed()

    def _file_changed(self, *_):
        f = self.file.currentData()
        if not f:
            return
        i = self.folder.findText(f["folder"])
        if i < 0:
            self.folder.addItem(f["folder"])
            i = self.folder.count() - 1
        self.folder.setCurrentIndex(i)
        for cb, _m in self.comp_checks:
            cb.deleteLater()
        self.comp_checks = []
        res = self.result or {}
        comps = gm.companions_for(f["name"], res.get("base", ""), f["folder"])
        if comps:
            self.comp_lay.addWidget(lbl := QLabel("Also needed by this kind of model:"))
            self.comp_checks.append((lbl, {}))
        for c in comps:
            d = gm.model_dir(c["folder"], self.fpaths)
            have = bool(d and (d / c["name"]).exists())
            cb = QCheckBox(f"{c['name']} → models/{c['folder']}  ({c.get('size_text') or '?'})"
                           + ("  - already there" if have else ""))
            cb.setChecked(not have)
            cb.setEnabled(not have)
            self.comp_lay.addWidget(cb)
            self.comp_checks.append((cb, c))
        self._update_where()

    def _update_where(self, *_):
        d = gm.model_dir(self.folder.currentText(), self.fpaths)
        self.where.setText(str(d) if d else "Set up AI Images first (Add-ons tab).")

    def link_plan(self) -> list[tuple[str, Path, int]]:
        f = self.file.currentData()
        if not f:
            return []
        d = gm.model_dir(self.folder.currentText(), self.fpaths)
        if d is None:
            return []
        plan = [(f["url"], d / gm.safe_name(f["name"]), int(f.get("size") or 0))]
        for cb, c in self.comp_checks:
            if c and isinstance(cb, QCheckBox) and cb.isChecked() and cb.isEnabled():
                cd = gm.model_dir(c["folder"], self.fpaths)
                if cd:
                    plan.append((c["url"], cd / c["name"], int(c.get("size") or 0)))
        return plan

    def download_link(self) -> None:
        plan = self.link_plan()
        if not plan:
            self.state.setText("⚠ Nothing to download - set up AI Images first.")
            return
        f = self.file.currentData()
        t = gm.type_for(self.folder.currentText(), f["name"], (self.result or {}).get("base", ""))
        if t:
            from . import workflows as wf
            st = {"model": plan[0][1].name}
            fam = gm.family(f["name"], (self.result or {}).get("base", ""))
            if t == "diffusion" and fam == "flux":
                st.update(clip="clip_l.safetensors", clip2="t5xxl_fp8_e4m3fn.safetensors", clip_type="flux",
                          vae="flux-vae-bf16.safetensors", cfg=1.0, steps=20)
            elif t == "diffusion" and fam == "krea":
                st.update(clip="qwen3vl_4b_fp8_scaled.safetensors", clip2="", clip_type="krea2",
                          vae="qwen_image_vae.safetensors")
            self._after = (t, st) if t in wf.TYPES else None
        self.start(plan)

    # ---- starter models --------------------------------------------------------------------------
    def _starter_page(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        self.gpu_label = help_label("Looking at your graphics card…")
        l.addWidget(self.gpu_label)
        row = QHBoxLayout()
        row.addWidget(QLabel("Show models for"))
        self.tier = QComboBox()
        for t, label in gm.TIER_LABELS.items():
            self.tier.addItem(label, t)
        self.tier.setCurrentIndex(1)
        row.addWidget(self.tier)
        row.addStretch(1)
        l.addLayout(row)
        self.starter_area = QScrollArea()
        self.starter_area.setWidgetResizable(True)
        self.starter_area.setFrameShape(QFrame.NoFrame)
        l.addWidget(self.starter_area, 1)
        l.addWidget(help_label("The list comes from Swale's signed online list (or the one built into Swale when "
                               "offline). Bigger models need more graphics memory; ComfyUI moves what doesn't fit "
                               "into system memory, which is slower. Licences differ - see each model's page."))
        self.tier.currentIndexChanged.connect(self.fill_starters)
        self.fill_starters()
        return w

    @staticmethod
    def _detect(detect_gpu=None):
        try:
            from . import gpu
            return (detect_gpu or gpu.detect)()
        except Exception:  # noqa: BLE001
            return None

    def _gpu_found(self, g) -> None:
        from . import gpu
        if g is None:
            self.gpu_label.setText("Couldn't read the graphics card - pick a size below.")
            return
        tier = gpu.vram_tier(g)
        mem = f", {g.vram / 2 ** 30:.0f} GB" if g.vram else ""
        kind = " (built-in graphics)" if g.igpu else ""
        self.gpu_label.setText(f"Your graphics: <b>{g.label}{mem}</b>{kind} - showing models that suit "
                               f"{gm.TIER_LABELS[tier]}. Pick another size to see more.")
        self.tier.setCurrentIndex(max(0, self.tier.findData(tier)))

    def fill_starters(self, *_):
        tier = int(self.tier.currentData() or 12)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 8, 0)
        models = gm.starters_for(tier)
        if not models:
            bl.addWidget(muted("No starter list available."))
        for m in models:
            fr = QFrame()
            fr.setObjectName("card")
            fl = QVBoxLayout(fr)
            miss = gm.missing_of(m, self.fpaths)
            size = sum(int(f.get("size") or 0) for f in miss)
            head = QLabel(f"<b>{m['name']}</b>  ·  {m.get('base', '')}  ·  {m.get('style', '')}"
                          + (f"  ·  for {gm.TIER_LABELS.get(int(m.get('tier') or 8), '')}" if int(m.get('tier') or 8) != tier else ""))
            head.setWordWrap(True)
            fl.addWidget(head)
            about = muted(m.get("about", "") + (f"  Licence: {m['license']}." if m.get("license") else ""))
            about.setWordWrap(True)
            fl.addWidget(about)
            if m.get("needs_node"):
                fl.addWidget(muted(f"Needs the {m['needs_node']} custom node in ComfyUI: {m.get('node_page', '')}"))
            row = QHBoxLayout()
            files = ", ".join(f["name"] for f in m["files"])
            st = muted(("All files are there." if not miss else f"To download: {gm.human(size)}") + f"  ({files})")
            st.setWordWrap(True)
            row.addWidget(st, 1)
            page = QPushButton("Model page")
            page.clicked.connect(lambda _=False, u=m.get("page", ""): u and QDesktopServices.openUrl(QUrl(u)))
            row.addWidget(page)
            btn = primary("Use it" if not miss else "Download")
            btn.clicked.connect(lambda _=False, mm=m: self.get_starter(mm))
            row.addWidget(btn)
            fl.addLayout(row)
            bl.addWidget(fr)
        bl.addStretch(1)
        self.starter_area.setWidget(box)

    def get_starter(self, m: dict) -> None:
        miss = gm.missing_of(m, self.fpaths)
        self._after = gm.settings_for(m)
        if not miss:
            self.use_model.emit(*self._after)
            self.state.setText(f"✔ {m['name']} picked in the AI Images tab.")
            return
        plan = []
        for f in miss:
            d = gm.model_dir(f["folder"], self.fpaths)
            if d is None:
                self.state.setText("⚠ Set up AI Images first (Add-ons tab).")
                return
            plan.append((f["url"], d / f["name"], int(f.get("size") or 0)))
        self.start(plan)

    # ---- keys ------------------------------------------------------------------------------------
    def _keys_page(self) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        keys = gm.load_keys()
        l.addWidget(help_label("Optional. Some models need you signed in: on Civitai mature (NSFW) models and some "
                               "early-access ones; on Hugging Face gated models (accept the terms on the model page "
                               "first). Keys are kept only on this computer, readable only by you, and are only "
                               "sent to their own site."))
        self.civitai_key = QLineEdit(keys.get("civitai", ""))
        self.civitai_key.setEchoMode(QLineEdit.Password)
        self.civitai_key.setPlaceholderText("Civitai: Account settings → API keys → Add API key")
        self.hf_token = QLineEdit(keys.get("hf", ""))
        self.hf_token.setEchoMode(QLineEdit.Password)
        self.hf_token.setPlaceholderText("Hugging Face: Settings → Access Tokens → a Read token")
        l.addWidget(QLabel("Civitai API key"))
        l.addWidget(self.civitai_key)
        l.addWidget(QLabel("Hugging Face token"))
        l.addWidget(self.hf_token)
        row = QHBoxLayout()
        self.chk_show = QCheckBox("Show")
        self.chk_show.toggled.connect(lambda on: [e.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password)
                                                  for e in (self.civitai_key, self.hf_token)])
        row.addWidget(self.chk_show)
        row.addStretch(1)
        b = QPushButton("Forget keys")
        b.clicked.connect(lambda: (self.civitai_key.clear(), self.hf_token.clear(), self.save_keys()))
        row.addWidget(b)
        b = primary("Save keys")
        b.clicked.connect(self.save_keys)
        row.addWidget(b)
        l.addLayout(row)
        self.keys_state = muted("")
        l.addWidget(self.keys_state)
        l.addStretch(1)
        return w

    def save_keys(self) -> None:
        gm.save_keys(self.civitai_key.text(), self.hf_token.text())
        self.keys_state.setText(f"Saved in {gm.keys_path()}" if gm.load_keys() else "No keys stored.")

    # ---- downloading -----------------------------------------------------------------------------
    def start(self, plan: list[tuple[str, Path, int]]) -> None:
        if self.busy:
            return
        need = sum(n for _u, p, n in plan if not p.exists())
        why = gm.check_space(plan[0][1].parent, need)
        if why:
            self.state.setText("⚠ " + why)
            return
        self.busy = True
        self.cancel = threading.Event()
        self.bar.show()
        self.bar.setValue(0)
        self.btn_cancel.show()
        self.btn_dl.setEnabled(False)

        def work():
            done = []
            try:
                for i, (url, dest, size) in enumerate(plan):
                    job = gm.Download(url, dest, size)
                    job.cancel = self.cancel
                    self.jobs = [job]
                    p = job.run(lambda n, t, name=dest.name, i=i: self.b.progress.emit(name, n, t, i, len(plan)))
                    done.append(str(gm.fix_folder(p, self.fpaths)))
                self.b.finished.emit(done, "")
            except Exception as e:  # noqa: BLE001
                self.b.finished.emit(done, str(e))
        threading.Thread(target=work, daemon=True).start()

    def cancel_downloads(self) -> None:
        self.cancel.set()
        self.state.setText("Cancelling… (what's downloaded so far is kept and resumes next time)")

    def _progress(self, name: str, n: int, t: int, i: int, count: int) -> None:
        if t:
            self.bar.setValue(int(1000 * (i + n / t) / count))
        self.state.setText(f"Downloading {name} ({i + 1} of {count})… {n / 1e6:,.0f}"
                           + (f" of {t / 1e6:,.0f} MB" if t else " MB"))

    def _finished(self, paths: list, err: str) -> None:
        self.busy = False
        self.bar.hide()
        self.btn_cancel.hide()
        self.btn_dl.setEnabled(self.result is not None)
        if paths:
            self.downloaded.emit()
        if err:
            self.state.setText(f"⚠ {err}")
            return
        where = str(Path(paths[0]).parent) if paths else ""
        self.state.setText(f"✔ Downloaded {len(paths)} file{'s' if len(paths) != 1 else ''}"
                           + (f" to {where}" if where else "") + ".")
        if self._after:
            self.use_model.emit(*self._after)
        self.fill_starters()

    def closeEvent(self, e) -> None:
        if self.busy:
            self.cancel.set()
        super().closeEvent(e)


def open_models_folder(fpaths: dict | None = None) -> None:
    d = gm.model_dir("checkpoints", fpaths)
    if d:
        open_folder(str(d.parent))
