"""'Set up AI Images': use a ComfyUI that's already here, pick a folder, or download Swale's own."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QRadioButton, QSpinBox, QVBoxLayout, QWidget)

from swale.ui.widgets import Collapsible, FolderPicker, muted

from . import config, gpu, locate


class _Gpu(QObject):
    done = Signal(object, object)       # GpuInfo, TorchChoice


class SetupDialog(QDialog):
    """result(): {"mode": "external", "install": ComfyInstall} or {"mode": "private", "torch": TorchChoice},
    plus "port", "extra_models", "extra_args"."""

    def __init__(self, parent=None, allow_private: bool = True, scan=None, detect_gpu=None):
        super().__init__(parent)
        self.setWindowTitle("Set up AI Images")
        self.setMinimumWidth(620)
        self._choice: dict | None = None
        self.torch_choice: gpu.TorchChoice | None = None
        cfg = config.load()
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        t = QLabel("<b>Which ComfyUI should AI Images use?</b>")
        lay.addWidget(t)
        lay.addWidget(muted("ComfyUI is the free program that actually makes the pictures. Using one you already "
                            "have downloads nothing big and uses the models you already have."))
        self.group = QButtonGroup(self)
        self.found = (scan or locate.candidates)()
        self.found_radios: list[tuple[QRadioButton, locate.ComfyInstall]] = []
        current = config.install()
        for inst in self.found[:6]:
            r = QRadioButton(f"Use {inst.label}")
            r.setToolTip(inst.root)
            self.group.addButton(r)
            lay.addWidget(r)
            py = "Python found" if inst.python else "its Python wasn't found - you'll be asked to pick it"
            lay.addWidget(self._indent(muted(f"{inst.root} · {py}")))
            self.found_radios.append((r, inst))
            if current and Path(current.root) == Path(inst.root):
                r.setChecked(True)
        if not self.found:
            lay.addWidget(muted("No ComfyUI was found in the usual places (~/ComfyUI, Stability Matrix, "
                                "ComfyUI Desktop, C:\\ComfyUI…)."))
        self.r_folder = QRadioButton("Use a ComfyUI in another folder")
        self.group.addButton(self.r_folder)
        lay.addWidget(self.r_folder)
        row = QWidget()
        rl = QHBoxLayout(row)
        rl.setContentsMargins(26, 0, 0, 0)
        self.folder = QLineEdit(current.root if current and current.kind != "private" and
                                not any(Path(i.root) == Path(current.root) for i in self.found) else "")
        self.folder.setPlaceholderText("The folder that contains ComfyUI's main.py")
        b = QPushButton("Browse…")
        b.clicked.connect(self._browse)
        self.folder.textEdited.connect(lambda _t: self.r_folder.setChecked(True))
        rl.addWidget(self.folder, 1)
        rl.addWidget(b)
        lay.addWidget(row)
        self.r_private = QRadioButton("Download a separate ComfyUI just for Swale")
        self.group.addButton(self.r_private)
        self.private_info = muted("Checking your graphics card…")
        if allow_private:
            lay.addWidget(self.r_private)
            lay.addWidget(self._indent(self.private_info))
        else:
            self.r_private.hide()
        if current and current.kind == "private" and allow_private:
            self.r_private.setChecked(True)
        if not self.group.checkedButton():
            (self.found_radios[0][0] if self.found_radios else self.r_private if allow_private else self.r_folder).setChecked(True)

        adv = QWidget()
        al = QVBoxLayout(adv)
        al.setContentsMargins(0, 0, 0, 0)
        al.addWidget(QLabel("Extra models folder (optional)"))
        al.addWidget(muted("Another folder with models to use as well, e.g. Stability Matrix's Data/Models or a "
                           "second drive. It needs sub-folders like checkpoints, loras, vae."))
        self.extra_models = FolderPicker(str(cfg.get("extra_models") or ""))
        al.addWidget(self.extra_models)
        prow = QHBoxLayout()
        prow.addWidget(QLabel("Port"))
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(int(cfg.get("port") or config.DEFAULT_PORT))
        prow.addWidget(self.port)
        prow.addWidget(muted("ComfyUI's usual port is 8188. If it's busy Swale picks the next free one."), 1)
        al.addLayout(prow)
        al.addWidget(QLabel("Extra launch options (optional)"))
        self.extra_args = QLineEdit(str(cfg.get("extra_args") or ""))
        self.extra_args.setPlaceholderText("e.g. --lowvram   or   --cpu")
        al.addWidget(self.extra_args)
        al.addWidget(muted("Added to ComfyUI's command line. --lowvram helps cards with 4-6 GB; --cpu runs on "
                           "the processor."))
        lay.addWidget(Collapsible("Advanced", adv, False))

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Set up")
        bb.button(QDialogButtonBox.Ok).setObjectName("primary")
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self._gpu = _Gpu()
        self._gpu.done.connect(self._gpu_done)
        detect = detect_gpu or gpu.detect

        def work():
            g = detect()
            self._gpu.done.emit(g, gpu.choose_torch(g))
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _indent(w: QWidget) -> QWidget:
        box = QWidget()
        l = QHBoxLayout(box)
        l.setContentsMargins(26, 0, 0, 0)
        l.addWidget(w, 1)
        return box

    def _gpu_done(self, g, choice) -> None:
        self.torch_choice = choice
        txt = (f"Found: {g.label}. Swale downloads ComfyUI + {choice.label} into its own folder "
               f"(about {choice.approx_gb:.0f} GB). No models are downloaded.")
        if choice.note:
            txt += "\n" + choice.note
        self.private_info.setText(txt)

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose your ComfyUI folder", self.folder.text() or str(Path.home()))
        if d:
            self.folder.setText(d)
            self.r_folder.setChecked(True)

    def _pick_python(self, inst: locate.ComfyInstall) -> bool:
        QMessageBox.information(self, "Set up AI Images",
                                f"Swale couldn't find the Python that runs the ComfyUI in\n{inst.root}\n\n"
                                "Pick its python executable (usually in a venv or .venv folder: "
                                + ("Scripts\\python.exe" if sys.platform == "win32" else "bin/python") + ").")
        f, _ = QFileDialog.getOpenFileName(self, "Choose ComfyUI's Python", inst.root,
                                           "Python (python.exe)" if sys.platform == "win32" else "Python (python*)")
        if not f:
            return False
        inst.python = f
        return True

    def choose(self) -> dict | None:
        """Work out the choice (no dialogs); None + message when it isn't usable."""
        b = self.group.checkedButton()
        out = {"port": self.port.value(), "extra_models": self.extra_models.path(),
               "extra_args": self.extra_args.text().strip()}
        for r, inst in self.found_radios:
            if b is r:
                return {**out, "mode": "external", "install": inst}
        if b is self.r_folder:
            inst = locate.install_from_folder(self.folder.text().strip())
            if not inst:
                return {**out, "mode": "error",
                        "error": "That folder doesn't contain ComfyUI (no main.py / comfy folder in it)."}
            return {**out, "mode": "external", "install": inst}
        if b is self.r_private:
            return {**out, "mode": "private", "torch": self.torch_choice or gpu.choose_torch(gpu.GpuInfo())}
        return None

    def _accept(self) -> None:
        c = self.choose()
        if not c:
            return
        if c["mode"] == "error":
            QMessageBox.warning(self, "Set up AI Images", c["error"])
            return
        if c["mode"] == "external" and not c["install"].python and not self._pick_python(c["install"]):
            return
        self._choice = c
        self.accept()

    def result_choice(self) -> dict | None:
        return self._choice
