"""AI Images: make pictures from text with ComfyUI - your own install, or a private copy Swale downloads.

PyTorch and ComfyUI are never part of Swale itself; models are never downloaded on their own.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from swale.addons.official.base import OfficialAddon
from swale.platform.base import popen_flags

from . import config


def _manifest_version() -> str:
    try:
        return json.loads((Path(__file__).with_name("addon.json")).read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return "0"


REQUIRED_NODES = ("CheckpointLoaderSimple", "UNETLoader", "CLIPLoader", "VAELoader", "KSampler", "CLIPTextEncode",
                  "EmptyLatentImage", "VAEDecode", "PreviewImage", "LoraLoader", "LoraLoaderModelOnly",
                  "CLIPSetLastLayer", "ConditioningZeroOut")


class AIImagesAddon(OfficialAddon):
    id = "images"
    version = _manifest_version()
    name = "AI Images"
    icon = "image-x-generic"
    description = ("Make pictures from a text prompt on your own computer with ComfyUI: SDXL / Pony / Illustrious "
                   "checkpoints, Krea 2 / Flux, and Anima, with LoRAs. Uses the ComfyUI and models you already "
                   "have, or downloads a private ComfyUI. Models are never downloaded without asking.")
    size_text = "Your ComfyUI: ~0 MB · own copy: 2-6 GB"
    order = 60
    import_check = ""
    pip_groups: list = []

    def __init__(self):
        self._pending: dict | None = None

    # ---- state ---------------------------------------------------------------------------------
    def runtime_stale(self) -> bool:
        inst = config.install()
        if not inst or inst.kind != "private":
            return False
        try:
            return (config.private_pylib() / ".swale-python").read_text().strip() != config.py_tag()
        except OSError:
            return False

    def runtime_installed(self) -> bool:
        inst = config.install()
        if not inst:
            return False
        if inst.kind == "private":
            return (config.private_pylib() / ".swale-python").exists() and not self.runtime_stale()
        return True

    def models_installed(self) -> bool:
        return True                     # models are the user's business; the tab says what's missing

    def is_installed(self) -> bool:
        return self.runtime_installed()

    def activate(self) -> None:         # ComfyUI runs in its own process - nothing to import here
        pass

    def deactivate(self) -> None:
        pass

    # ---- install --------------------------------------------------------------------------------
    def prepare_install(self, parent=None) -> bool:
        """Ask which ComfyUI to use (the Add-ons tab calls this on the UI thread before install())."""
        from .setup_dialog import SetupDialog
        d = SetupDialog(parent)
        if d.exec() != SetupDialog.Accepted:
            return False
        self._pending = d.result_choice()
        return bool(self._pending)

    def install(self, progress, log, cancel) -> None:
        choice, self._pending = self._pending, None
        if choice is None:                      # no dialog (e.g. a script): the first usable ComfyUI found
            from . import locate
            found = [i for i in locate.candidates() if i.python]
            if not found:
                raise RuntimeError("No ComfyUI found - press Install in the Add-ons tab to choose one.")
            choice = {"mode": "external", "install": found[0]}
        opts = {k: choice[k] for k in ("port", "extra_models", "extra_args") if k in choice}
        if choice["mode"] == "private":
            from . import private
            why = private.python_ok()
            if why:
                raise RuntimeError(why)
            private.install(self, choice["torch"], progress, log, cancel)
            config.update(**opts)
        else:
            inst = choice["install"]
            progress(20, f"Checking the ComfyUI in {inst.root}…")
            log(f"ComfyUI: {inst.root}\nPython: {inst.python}")
            info = self.check_external(inst)
            log(info)
            config.update(install=inst.to_dict(), mode="external", **opts)
        from .engine import ImageEngine
        ImageEngine.reset()
        progress(100, "Ready - press Start image engine (ComfyUI) or Generate in the AI Images tab")

    @staticmethod
    def check_external(inst) -> str:
        """Make sure the ComfyUI's Python has PyTorch (quick, nothing is changed)."""
        code = ("import sys\ntry:\n import torch\nexcept Exception as e:\n print('NO-TORCH', e); sys.exit(3)\n"
                "gpu = 'cpu'\n"
                "try:\n if torch.cuda.is_available(): gpu = ('rocm ' if torch.version.hip else 'cuda ') + "
                "torch.cuda.get_device_name(0)\n elif getattr(torch, 'xpu', None) and torch.xpu.is_available(): gpu='xpu'\n"
                "except Exception: pass\nprint('torch', torch.__version__, gpu)\n")
        try:
            r = subprocess.run([inst.python, "-c", code], cwd=inst.root, capture_output=True, text=True, timeout=180,
                               **popen_flags())
        except (OSError, subprocess.SubprocessError) as e:
            raise RuntimeError(f"Couldn't run ComfyUI's Python ({inst.python}): {e}") from e
        if r.returncode == 3 or "NO-TORCH" in r.stdout:
            raise RuntimeError("This ComfyUI's Python has no PyTorch. Start ComfyUI once the way you normally do "
                               "so it finishes installing, or choose 'Download a separate ComfyUI'.")
        if r.returncode != 0:
            raise RuntimeError("ComfyUI's Python didn't run: " + (r.stderr.strip().splitlines() or ["?"])[-1])
        return r.stdout.strip()

    def remove(self) -> None:
        """Forget the setup. Your own ComfyUI and every model file are left alone; for Swale's own
        copy, ComfyUI's code and Python packages are deleted (models in <data>/ai-images stay)."""
        from .engine import ImageEngine
        ImageEngine.shutdown()
        shutil.rmtree(config.runtime_dir(), ignore_errors=True)

    def remove_text(self) -> str:
        inst = config.install()
        if inst and inst.kind == "private":
            return (f"Remove AI Images? Swale's own ComfyUI copy and its Python packages are deleted. Model files "
                    f"in {config.private_data() / 'models'} and your pictures are kept.")
        return ("Remove AI Images? Swale only forgets which ComfyUI to use - your ComfyUI, your models and your "
                "pictures are not touched.")

    # ---- self-test (after an add-on update) -------------------------------------------------------
    def selftest(self) -> str:
        """Start the engine, check ComfyUI answers /object_info with every node Swale needs, and - only if
        a checkpoint is already set up and found - make one tiny 64×64 picture. Then stop it again."""
        from . import workflows as wf
        from .engine import ImageEngine
        other = ImageEngine.find_running()      # the user's own ComfyUI on the usual port: leave it alone
        ImageEngine.start(timeout=240)
        try:
            info = ImageEngine.object_info()
            missing = [n for n in REQUIRED_NODES if n not in info]
            if missing:
                raise RuntimeError("ComfyUI is missing nodes: " + ", ".join(missing))
            note = f"engine OK ({len(info)} nodes)"
            try:
                from swale.settings import Settings
                s = wf.normalize(Settings().get("img_settings"))
            except Exception:  # noqa: BLE001
                s = None
            if s and not other and s["type"] == "checkpoint" and s["per_type"]["checkpoint"]["model"] in wf.file_list(info, "checkpoints"):
                import threading
                import tempfile
                from . import generate
                t = wf.normalize(s)
                t["per_type"]["checkpoint"].update(width=64, height=64, steps=1, loras=[], vae="")
                t.update(batch=1, runs=1, prompt="test", random_seed=False, seed=1, mode="txt2img", hires_on=False)
                with tempfile.TemporaryDirectory(prefix="swale-img-test-") as td:
                    res = generate.run(ImageEngine.client(), t, info, Path(td), "test", lambda *_: None,
                                       lambda *_: None, threading.Event())
                    if not res or Path(res[0].path).stat().st_size < 50:
                        raise RuntimeError("the test picture came out empty")
                note += ", test picture OK"
            return note
        finally:
            ImageEngine.stop()

    def on_close(self) -> None:
        from .engine import ImageEngine
        ImageEngine.shutdown()

    def create_widget(self, ctx):
        from .widget import ImagesWidget
        return ImagesWidget(ctx, self)
