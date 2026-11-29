"""AI Images add-on tests (headless).  QT_QPA_PLATFORM=offscreen python -m tests.test_images

A fake ComfyUI (tests/fake_comfy.py: HTTP + websocket, no GPU) stands in for the engine. Every
graph is also checked against a real ComfyUI's /object_info (tests/fixtures). With a real ComfyUI
on this machine (SWALE_REAL_COMFY=<folder>, SWALE_REAL_COMFY_PY=<its python>; defaults to
/workspace/ComfyUI + /workspace/cenv if present) the graphs of all three model types are queued on
it with placeholder model files - ComfyUI must accept them (it then fails on the fake weights).
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="swale-img-"))
HOME = TMP / "home"
HOME.mkdir()
os.environ.update(HOME=str(HOME), XDG_CONFIG_HOME=str(HOME / ".config"), XDG_DATA_HOME=str(HOME / ".local/share"),
                  QT_QPA_PLATFORM=os.environ.get("QT_QPA_PLATFORM", "offscreen"), SWALE_NO_FIRST_RUN="1")
for k in ("APPIMAGE", "APPDIR", "SWALE_BIN", "SWALE_EXE", "FAKE_COMFY_MODE", "SWALE_NO_ADDON_OVERRIDE"):
    os.environ.pop(k, None)
os.environ["SWALE_NO_CORE_UPDATE"] = "1"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
(HOME / ".config").mkdir(parents=True)
(HOME / ".config/user-dirs.dirs").write_text('XDG_PICTURES_DIR="$HOME/Pictures"\nXDG_MUSIC_DIR="$HOME/Music"\n')
REAL_COMFY = Path(os.environ.get("SWALE_REAL_COMFY", "/workspace/ComfyUI"))
REAL_PY = Path(os.environ.get("SWALE_REAL_COMFY_PY", "/workspace/cenv/bin/python"))

import fake_comfy  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name):
    def deco(fn):
        t0 = time.time()
        try:
            info = fn()
            results.append((name, True, f"{info or ''} [{time.time() - t0:.1f}s]"))
            print(f"[PASS] {name}: {results[-1][2]}", flush=True)
        except Exception as e:  # noqa: BLE001
            results.append((name, False, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=8)}"))
            print(f"[FAIL] {name}: {results[-1][2]}", flush=True)
        return fn
    return deco


def pump(app, secs=0.3, until=None):
    end = time.time() + secs
    while time.time() < end:
        app.processEvents()
        if until and until():
            return True
        time.sleep(0.02)
    return bool(until and until())


def write_safetensors(path: Path, keys: list[str], meta: dict | None = None) -> Path:
    head = {k: {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]} for k in keys}
    if meta:
        head["__metadata__"] = meta
    raw = json.dumps(head).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0\0")
    return path


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:   # a zombie counts as gone
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return False


def main() -> int:  # noqa: C901
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton
    app = QApplication(["swale-test"])
    from swale.theme import apply_theme
    apply_theme(app)
    import swale
    from swale.addons.official.images import config, engine, generate, gpu, locate, models, private
    from swale.addons.official.images import workflows as wf
    from swale.addons.official.images.api import ComfyClient, free_port
    E = engine.ImageEngine
    OI = json.loads((ROOT / "tests/fixtures/comfy_object_info.json").read_text())
    V = swale.__version__

    # ================================================================ registration
    @check("AI Images is an official add-on: manifest, registry, sidebar glyph, notes pages, version")
    def _():
        man = json.loads((ROOT / "swale/addons/official/images/addon.json").read_text())
        assert man["id"] == "images" and man["name"] == "AI Images" and man["min_swale"] == V, man
        from swale.addons import official
        assert "images" in official.OFFICIAL_IDS
        names = [a.name for a in official.official_addons()]
        assert names == ["TTS & Ambience", "AI Images"], names
        from swale.app import SIDEBAR_GLYPHS
        assert SIDEBAR_GLYPHS["AI Images"]
        a = [x for x in official.official_addons() if x.id == "images"][0]
        pages = sorted(p.name for p in a.notes_dir().glob("*.md"))
        assert len(pages) == 4, pages
        assert not a.is_installed()
        src = "".join(p.read_text() for p in (ROOT / "swale/addons/official/images").glob("*.py"))
        for bad in ("Ly" + "ri", "#7c4dff", "purple", "violet"):
            assert bad not in src, bad
        return f"add-on {man['version']}, {len(pages)} notes pages"

    # ================================================================ finding ComfyUI
    @check("finds existing ComfyUI: ~/ComfyUI, Stability Matrix (default, library.json, portable), picked folder")
    def _():
        fake_comfy.make_fake_root(HOME / "ComfyUI")
        sm = HOME / ".local/share/StabilityMatrix/Packages/ComfyUI"
        fake_comfy.make_fake_root(sm)
        lib = TMP / "SMLib"
        fake_comfy.make_fake_root(lib / "Packages" / "ComfyUI-Zluda", with_venv=False)
        (HOME / ".config/StabilityMatrix").mkdir(parents=True)
        (HOME / ".config/StabilityMatrix/library.json").write_text(json.dumps({"LibraryPath": str(lib)}))
        port = HOME / "Applications" / "StabilityMatrix-linux-x64" / "Data" / "Packages" / "ComfyUI"
        fake_comfy.make_fake_root(port)
        (HOME / "notcomfy").mkdir()
        (HOME / "notcomfy" / "main.py").write_text("")
        found = locate.candidates()
        roots = [Path(f.root) for f in found]
        assert roots[0] == HOME / "ComfyUI", roots
        assert sm in roots and lib / "Packages" / "ComfyUI-Zluda" in roots and port in roots, roots
        byroot = {Path(f.root): f for f in found}
        assert byroot[HOME / "ComfyUI"].python.endswith("venv/bin/python") and byroot[HOME / "ComfyUI"].label == "~/ComfyUI"
        assert byroot[sm].kind == "stability-matrix" and byroot[sm].label == "Stability Matrix · ComfyUI"
        assert byroot[lib / "Packages" / "ComfyUI-Zluda"].python == ""          # -> the dialog asks for it
        assert len(roots) == len(set(roots))
        # a picked folder: the folder itself or its parent
        inst = locate.install_from_folder(str(HOME / "Applications" / "StabilityMatrix-linux-x64" / "Data" / "Packages"
                                              / "ComfyUI"))
        assert inst and inst.kind == "stability-matrix"
        assert locate.install_from_folder(str(HOME)) and Path(locate.install_from_folder(str(HOME)).root) == HOME / "ComfyUI"
        assert locate.install_from_folder(str(HOME / "notcomfy")) is None
        # portable build's python_embeded
        pr = TMP / "ComfyUI_windows_portable"
        fake_comfy.make_fake_root(pr / "ComfyUI", with_venv=False)
        (pr / "python_embeded").mkdir()
        (pr / "python_embeded" / ("python.exe" if sys.platform == "win32" else "python3")).write_text("")
        assert locate.find_python(pr / "ComfyUI").endswith(("python3", "python.exe"))
        return f"{len(found)} found: " + ", ".join(f.label for f in found)

    @check("Windows spots: ComfyUI Desktop (basePath + .venv + extra models config) and %APPDATA% Stability Matrix")
    def _():
        appdata, local = TMP / "win/Roaming", TMP / "win/Local"
        base = TMP / "win/Documents/ComfyUI"
        code = local / "Programs" / "ComfyUI" / "resources" / "ComfyUI"
        fake_comfy.make_fake_root(code, with_venv=False)
        (base / ".venv" / "Scripts").mkdir(parents=True)
        (base / ".venv" / "Scripts" / "python.exe").write_text("")
        (appdata / "ComfyUI").mkdir(parents=True)
        (appdata / "ComfyUI" / "config.json").write_text(json.dumps({"basePath": str(base)}))
        (appdata / "ComfyUI" / "extra_models_config.yaml").write_text("x: 1\n")
        fake_comfy.make_fake_root(appdata / "StabilityMatrix" / "Packages" / "ComfyUI", with_venv=False)
        old = (locate.IS_WIN, os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA"))
        locate.IS_WIN = True
        os.environ.update(APPDATA=str(appdata), LOCALAPPDATA=str(local))
        try:
            d = locate._desktop_installs()
            assert d and d[0].kind == "desktop" and d[0].python.endswith("python.exe"), d
            assert d[0].args[:2] == ["--base-directory", str(base)] and "--extra-model-paths-config" in d[0].args
            sm = [p for p in locate._sm_package_dirs() if p.exists()]
            assert appdata / "StabilityMatrix" / "Packages" in sm, sm
        finally:
            locate.IS_WIN = old[0]
            for k, v in (("APPDATA", old[1]), ("LOCALAPPDATA", old[2])):
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        return "desktop app + Stability Matrix found"

    @check("PyTorch build per OS + graphics card; versions pinned from PyTorch's own index")
    def _():
        G = gpu.GpuInfo
        assert gpu.choose_torch(G("nvidia", "RTX 4070", (13, 0))).flavor == "cu130"
        assert gpu.choose_torch(G("nvidia", "GTX 1080", (12, 4))).flavor == "cu126"
        assert gpu.choose_torch(G("amd", "RX 7800 XT"), "linux").flavor.startswith("rocm")
        w = gpu.choose_torch(G("amd", "RX 7800 XT"), "win32")
        assert w.flavor == "cpu" and "Windows" in w.note and "point Swale at it" in w.note
        assert gpu.choose_torch(G("intel", "Arc A770")).flavor == "xpu"
        assert gpu.choose_torch(G()).flavor == "cpu"
        tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
        plat = "win_amd64" if sys.platform == "win32" else "manylinux_2_28_x86_64"
        html = "".join(f'<a href="x">torch-{v}%2Bcu130-{tag}-{tag}{ft}-{plat}.whl</a>\n'
                       for v, ft in (("2.13.0", ""), ("2.14.1", ""), ("2.15.0", "t")))
        html += f'<a>torch-2.16.0%2Bcu126-{tag}-{tag}-{plat}.whl</a>'

        class R:
            def __init__(self, b):
                self.b = b

            def read(self):
                return self.b.encode()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        v = gpu.wheel_version(gpu.TorchChoice("cu130", "x"), "torch", opener=lambda u, timeout=0: R(html))
        assert v == "2.14.1+cu130", v           # newest normal (not free-threaded) cu130 build
        return f"detected here: {gpu.detect().label}"

    # ================================================================ graphs
    def S(t, **kw):
        s = wf.fresh_settings()
        s["type"] = t
        s["prompt"] = "a cabin by a lake"
        s["per_type"][t].update(kw)
        return s

    @check("graphs: Checkpoint (CLIP skip, VAE override, LoRA chain), all valid against real ComfyUI node specs")
    def _():
        s = S("checkpoint", model="ponyV6.safetensors")
        g = wf.build_graph(s, 7, OI)
        assert wf.validate(g, OI) == [], wf.validate(g, OI)
        assert g["clipskip"]["inputs"] == {"clip": ["ckpt", 1], "stop_at_clip_layer": -2}
        assert g["pos"]["inputs"]["clip"] == ["clipskip", 0] and g["decode"]["inputs"]["vae"] == ["ckpt", 2]
        assert g["neg"]["class_type"] == "CLIPTextEncode" and "bad anatomy" in g["neg"]["inputs"]["text"]
        assert g["sampler"]["inputs"]["steps"] == 28 and g["sampler"]["inputs"]["sampler_name"] == "dpmpp_2m"
        assert g["save"]["class_type"] == "PreviewImage"
        s["per_type"]["checkpoint"].update(vae="sdxl_vae.safetensors", clip_skip=0, loras=[
            {"on": True, "name": "style_sdxl.safetensors", "strength": 0.7}, {"on": False, "name": "x", "strength": 1},
            {"on": True, "name": "style_sdxl.safetensors", "strength": 0.5}])
        s = wf.normalize(s)
        g = wf.build_graph(s, 7, OI)
        assert wf.validate(g, OI) == [], wf.validate(g, OI)
        assert "clipskip" not in g and g["decode"]["inputs"]["vae"] == ["vae", 0]
        assert g["lora1"]["class_type"] == "LoraLoader" and g["lora3"]["inputs"]["model"] == ["lora1", 0]
        assert "lora2" not in g and g["sampler"]["inputs"]["model"] == ["lora3", 0] and g["pos"]["inputs"]["clip"] == ["lora3", 1]
        return f"{len(g)} nodes"

    @check("graphs: Diffusion model - Krea 2 (CLIPLoader krea2) and Flux (DualCLIPLoader + FluxGuidance)")
    def _():
        s = S("diffusion", model="krea2_turbo_fp8_scaled.safetensors")
        s["per_type"]["diffusion"]["loras"][0] = {"on": True, "name": "style_sdxl.safetensors", "strength": 1.0}
        g = wf.build_graph(s, 1, OI)
        assert wf.validate(g, OI) == [], wf.validate(g, OI)
        assert g["clip"]["inputs"] == {"clip_name": "qwen3vl_4b_fp8_scaled.safetensors", "type": "krea2", "device": "default"}
        assert g["unet"]["class_type"] == "UNETLoader" and g["vae"]["inputs"]["vae_name"] == "qwen_image_vae.safetensors"
        assert g["neg"]["class_type"] == "ConditioningZeroOut" and "guidance" not in g
        assert g["lora1"]["class_type"] == "LoraLoaderModelOnly"
        assert (g["sampler"]["inputs"]["steps"], g["sampler"]["inputs"]["cfg"]) == (8, 1.0)
        f = S("diffusion", model="flux1-dev.safetensors", clip="clip_l.safetensors", clip2="t5xxl_fp8_e4m3fn.safetensors",
              clip_type="flux", vae="ae.safetensors", guidance=3.5)
        g = wf.build_graph(f, 1, OI)
        assert wf.validate(g, OI) == [], wf.validate(g, OI)
        assert g["clip"]["class_type"] == "DualCLIPLoader" and g["sampler"]["inputs"]["positive"] == ["guidance", 0]
        return "ok"

    @check("graphs: Anima (UNETLoader, qwen_3_06b_base via CLIPLoader stable_diffusion, qwen_image_vae, no CLIP skip)")
    def _():
        s = S("anima", model="anima-preview2.safetensors")
        s["per_type"]["anima"]["loras"][1] = {"on": True, "name": "anima_style.safetensors", "strength": 0.8}
        g = wf.build_graph(s, 3, OI)
        assert wf.validate(g, OI) == [], wf.validate(g, OI)
        assert g["model"]["class_type"] == "UNETLoader" and g["model"]["inputs"]["weight_dtype"] == "default"
        assert g["clip"]["inputs"]["clip_name"] == "qwen_3_06b_base.safetensors" and g["clip"]["inputs"]["type"] == "stable_diffusion"
        assert g["vae"]["inputs"]["vae_name"] == "qwen_image_vae.safetensors"
        assert "clipskip" not in g and g["lora2"]["class_type"] == "LoraLoaderModelOnly"
        assert (g["sampler"]["inputs"]["steps"], g["sampler"]["inputs"]["cfg"], g["latent"]["inputs"]["width"]) == (10, 1.0, 832)
        # an Anima file in models/checkpoints: listed with a prefix, loaded with CheckpointLoaderSimple (model only)
        lst = wf.anima_models(OI)
        assert "checkpoints::anima-preview.safetensors" in lst and "sdxl_base.safetensors" not in lst
        s["per_type"]["anima"]["model"] = "checkpoints::anima-preview.safetensors"
        g = wf.build_graph(s, 3, OI)
        assert g["model"] == {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "anima-preview.safetensors"}}
        assert wf.validate(g, OI) == [] and g["pos"]["inputs"]["clip"] == ["clip", 0]
        return "ok"

    @check("validation explains problems in plain words; ComfyUI errors get tips (no CLIP, out of memory, mismatch)")
    def _():
        g = wf.build_graph(S("checkpoint", model="missing.safetensors"), 1, OI)
        p = wf.validate(g, OI)
        assert p == ["Checkpoint: 'missing.safetensors' isn't available for ckpt_name."], p
        g["x"] = {"class_type": "NopeNode", "inputs": {}}
        g["decode"]["inputs"]["samples"] = ["gone", 0]
        p = wf.validate(g, OI)
        assert any("no 'NopeNode' node" in x for x in p) and any("missing node" in x for x in p), p
        assert "Anima" in wf.hint_for("'NoneType' object has no attribute 'clone'", "checkpoint")
        assert "memory" in wf.hint_for("CUDA error: out of memory", "anima")
        assert "qwen_3_06b_base" in wf.hint_for("size mismatch for blocks", "anima")
        assert "LoRAs" in wf.hint_for("mat1 and mat2 shapes cannot be multiplied", "checkpoint")
        assert "Update ComfyUI" in wf.hint_for("unknown clip type krea2", "diffusion")
        txt = wf.describe_node_errors({"node_errors": {"clip": {"errors": [{"message": "Value not in list",
                                                                            "details": "type: 'krea2'"}]}}})
        assert txt == "• Text encoder: Value not in list - type: 'krea2'", txt
        return "ok"

    @check("each model type remembers its own settings; damaged settings are repaired with defaults")
    def _():
        s = wf.normalize({"type": "anima", "per_type": {"anima": {"steps": 33, "loras": "junk"},
                                                        "checkpoint": {"cfg": 4.5, "bogus": 1}}, "batch": 3})
        assert s["type"] == "anima" and s["per_type"]["anima"]["steps"] == 33 and s["batch"] == 3
        assert s["per_type"]["checkpoint"]["cfg"] == 4.5 and "bogus" not in s["per_type"]["checkpoint"]
        assert len(s["per_type"]["anima"]["loras"]) == wf.MAX_LORAS
        assert s["per_type"]["diffusion"]["clip_type"] == "krea2"
        assert wf.normalize("nonsense")["type"] == "checkpoint" and wf.normalize({"type": "zzz"})["type"] == "checkpoint"
        assert wf.snap(833, 8) == 832 and wf.snap(10) == 64
        return "ok"

    # ================================================================ models
    MODELS = TMP / "models"
    write_safetensors(MODELS / "checkpoints/sdxl_base.safetensors",
                      ["model.diffusion_model.input_blocks.0.0.weight", "conditioner.embedders.1.model.ln_final.weight",
                       "first_stage_model.decoder.conv_in.weight"])
    write_safetensors(MODELS / "checkpoints/ponyV6.safetensors",
                      ["model.diffusion_model.out.0.weight", "conditioner.embedders.0.transformer.x",
                       "conditioner.embedders.1.model.x", "first_stage_model.encoder.x"])
    write_safetensors(MODELS / "checkpoints/anima-preview.safetensors", ["net.blocks.0.self_attn.q_proj.weight",
                                                                         "net.llm_adapter.x"])
    write_safetensors(MODELS / "diffusion_models/krea2_turbo_fp8_scaled.safetensors",
                      ["transformer_blocks.0.attn.to_q.weight", "transformer_blocks.0.attn.to_k.weight"])
    write_safetensors(MODELS / "diffusion_models/flux1-dev.safetensors", ["double_blocks.0.img_attn.qkv.weight"])
    write_safetensors(MODELS / "diffusion_models/anima-preview2.safetensors", ["net.blocks.0.x", "net.llm_adapter.y"])
    write_safetensors(MODELS / "diffusion_models/sneaky_ckpt.safetensors",
                      ["model.diffusion_model.x", "conditioner.embedders.1.model.x", "first_stage_model.x"])
    write_safetensors(MODELS / "loras/style_sdxl.safetensors", ["lora_unet_down.lora_down.weight"])
    write_safetensors(MODELS / "vae/qwen_image_vae.safetensors", ["encoder.conv_in.weight", "decoder.conv_in.weight"])
    write_safetensors(MODELS / "text_encoders/qwen_3_06b_base.safetensors", ["model.layers.0.x", "embed_tokens.weight"])
    write_safetensors(MODELS / "checkpoints/modelonly.safetensors", ["model.diffusion_model.input_blocks.0.0.weight"])
    FP = {k: [str(MODELS / k)] for k in ("checkpoints", "diffusion_models", "text_encoders", "vae", "loras")}

    @check("model files are recognised from their headers (checkpoint / diffusion / Anima / LoRA / VAE / text encoder)")
    def _():
        c = models.classify
        assert c(MODELS / "checkpoints/sdxl_base.safetensors") == {"kind": "checkpoint", "base": "sdxl", "has_clip": True,
                                                                    "has_vae": True}
        assert c(MODELS / "checkpoints/anima-preview.safetensors")["kind"] == "anima"
        assert c(MODELS / "diffusion_models/krea2_turbo_fp8_scaled.safetensors")["kind"] == "diffusion"
        assert c(MODELS / "diffusion_models/flux1-dev.safetensors")["base"] == "flux"
        assert c(MODELS / "loras/style_sdxl.safetensors")["kind"] == "lora"
        assert c(MODELS / "vae/qwen_image_vae.safetensors")["kind"] == "vae"
        assert c(MODELS / "text_encoders/qwen_3_06b_base.safetensors")["kind"] == "text_encoder"
        assert c(MODELS / "checkpoints/modelonly.safetensors")["kind"] == "diffusion"
        (TMP / "junk.safetensors").write_bytes(b"\xff" * 20)
        assert c(TMP / "junk.safetensors")["kind"] == "unknown"
        return "ok"

    @check("wrong model type is spotted and the right one suggested")
    def _():
        tw = models.type_warning
        assert tw("checkpoint", "anima-preview.safetensors", OI, FP)[1] == "anima"
        assert tw("checkpoint", "modelonly.safetensors", OI, FP)[1] == "diffusion"
        assert tw("checkpoint", "sdxl_base.safetensors", OI, FP) == ("", "")
        assert tw("diffusion", "sneaky_ckpt.safetensors", OI, FP)[1] == "checkpoint"
        assert tw("diffusion", "anima-preview2.safetensors", OI, FP)[1] == "anima"
        assert tw("diffusion", "krea2_turbo_fp8_scaled.safetensors", OI, FP) == ("", "")
        return "ok"

    @check("missing files: which file, what it's for, the folder and the download link (never downloaded by itself)")
    def _():
        oi = json.loads(json.dumps(OI))
        oi["CLIPLoader"]["input"]["required"]["clip_name"][0] = ["clip_l.safetensors"]
        oi["VAELoader"]["input"]["required"]["vae_name"][0] = ["sdxl_vae.safetensors"]
        miss = models.missing_files(S("anima", model="anima-preview2.safetensors"), oi)
        names = [m["name"] for m in miss]
        assert names == ["qwen_3_06b_base.safetensors", "qwen_image_vae.safetensors"], names
        assert miss[0]["url"].startswith("https://huggingface.co/circlestone-labs/Anima/") and miss[0]["folder"] == "text_encoders"
        assert "1.2 GB" in miss[0]["size"] and "Anima" in miss[0]["what"]
        assert models.missing_files(S("checkpoint", model="sdxl_base.safetensors"), OI) == []
        m = models.missing_files(S("checkpoint", model=""), OI)
        assert m and m[0]["field"] == "model" and m[0]["name"] == ""
        assert models.first_dir("diffusion_models", {"diffusion_models": ["/c/models/unet", "/c/models/diffusion_models",
                                                                          "/c/output/diffusion_models"]}) == \
            Path("/c/models/diffusion_models")
        assert models.resolve("checkpoints::anima-preview.safetensors", "checkpoints", FP)
        assert models.pick_default(["a/qwen_image_vae.safetensors"], "qwen_image_vae.safetensors") == "a/qwen_image_vae.safetensors"
        return "ok"

    # ================================================================ engine
    fake_root = HOME / "ComfyUI"
    inst = locate.install_from_folder(str(fake_root))
    PORT = free_port(8240)
    args_file = TMP / "args.json"
    os.environ["FAKE_COMFY_ARGS"] = str(args_file)
    os.environ["FAKE_COMFY_MODELS"] = str(MODELS)

    @check("engine: starts the chosen ComfyUI with its own Python on 127.0.0.1, status shows memory, Stop ends it")
    def _():
        config.save({"install": inst.to_dict(), "mode": "external", "port": PORT,
                     "extra_models": str(TMP / "SMModels"), "extra_args": "--lowvram --preview-method auto"})
        (TMP / "SMModels" / "StableDiffusion").mkdir(parents=True)
        (TMP / "SMModels" / "Lora").mkdir()
        assert not E.running() and E.status_text() == "Stopped"
        E.start(timeout=30)
        assert E.running() and E.owned and not E.attached
        a = json.loads(args_file.read_text())
        argv = a["argv"]
        assert a["cwd"] == str(fake_root)
        for want in ("--listen", "127.0.0.1", "--port", str(PORT), "--disable-auto-launch", "--lowvram",
                     "--extra-model-paths-config"):
            assert want in argv, (want, argv)
        y = (config.runtime_dir() / "extra_model_paths.yaml").read_text()
        assert "checkpoints: |\n        StableDiffusion" in y and "loras: |\n        Lora" in y, y
        st = E.status_text()
        assert st.startswith("Running · graphics memory in use 2.5 of 8.0 GB") and f"port {PORT}" in st, st
        pid = a["pid"]
        assert (config.runtime_dir() / "engine.pid").read_text().split()[0] == str(E.proc.pid)
        E.stop()
        time.sleep(0.3)
        assert not E.running() and not alive(pid) and E.status_text() == "Stopped"
        assert not (config.runtime_dir() / "engine.pid").exists()
        return st

    @check("engine: a broken ComfyUI gives a plain reason (no PyTorch); a busy port moves to the next free one")
    def _():
        os.environ["FAKE_COMFY_MODE"] = "crash"
        try:
            E.start(timeout=20)
            raise AssertionError("started")
        except engine.EngineError as e:
            assert "has no PyTorch" in str(e), e
        finally:
            os.environ.pop("FAKE_COMFY_MODE")
        assert not E.running() and E.proc is None
        import socket
        bport = free_port(PORT + 40)
        config.update(port=bport)
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", bport))
        blocker.listen(1)
        try:
            E.start(timeout=30)
            assert E.port != bport and E.running(), E.port
        finally:
            E.stop()
            blocker.close()
            config.update(port=PORT)
        assert "No module named 'torch'" not in engine.explain_failure("x\nOSError: [Errno 98] address already in use")
        assert "port" in engine.explain_failure("OSError: [Errno 98] address already in use")
        return "ok"

    @check("engine: a ComfyUI the user started is found, used, and never stopped (Stop / closing only disconnect)")
    def _():
        p2 = free_port(PORT + 5)
        env = dict(os.environ)
        env.pop("FAKE_COMFY_ARGS", None)
        own = subprocess.Popen([sys.executable, str(ROOT / "tests/fake_comfy.py"), "--port", str(p2)], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            c = ComfyClient("127.0.0.1", p2)
            for _ in range(100):
                if c.alive(0.5):
                    break
                time.sleep(0.1)
            assert E.find_running(p2) == p2 and E.find_running(free_port(p2 + 1)) == 0
            E.start(use_existing=p2)
            assert E.running() and E.attached and not E.owned
            assert "Using your own ComfyUI" in E.status_text() and "won't close it" in E.status_text()
            assert len(E.object_info()) == len(OI)
            E.stop()
            assert not E.running() and own.poll() is None
            E.start(use_existing=p2)
            E.shutdown()
            assert own.poll() is None and not E.running()
        finally:
            own.terminate()
            own.wait(5)
        return "user's ComfyUI kept running"

    @check("engine: ComfyUI dies with Swale - even when Swale is killed (kernel death signal); spawn thread may end")
    def _():
        code = f"""
import os, sys, threading, time, json
sys.path.insert(0, {str(ROOT)!r})
from swale.addons.official.images.engine import ImageEngine as E
t = threading.Thread(target=E.start, kwargs={{"timeout": 30}})
t.start(); t.join()            # started from a worker thread that ends right away (like the Start button)
time.sleep(1.5)
print(json.dumps({{"pid": E.proc.pid, "running": E.running()}}), flush=True)
time.sleep(60)
"""
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, env=dict(os.environ))
        line = p.stdout.readline()
        d = json.loads(line)
        assert d["running"] and alive(d["pid"]), d          # the worker thread ended, ComfyUI kept running
        p.send_signal(signal.SIGKILL)                        # Swale "crashes"
        p.wait(5)
        for _ in range(50):
            if not alive(d["pid"]):
                break
            time.sleep(0.1)
        assert not alive(d["pid"]), "ComfyUI outlived a killed Swale"
        # normal interpreter exit (atexit) also stops it
        p = subprocess.Popen([sys.executable, "-c", code.replace("time.sleep(60)", "")], stdout=subprocess.PIPE,
                             text=True, env=dict(os.environ))
        d = json.loads(p.stdout.readline())
        p.wait(20)
        time.sleep(0.3)
        assert not alive(d["pid"])
        return "stopped after SIGKILL and at exit"

    @check("engine: a ComfyUI left over by an earlier Swale is stopped at the next start (only if it is that ComfyUI)")
    def _():
        env = dict(os.environ)
        env.pop("FAKE_COMFY_ARGS", None)
        p3 = free_port(PORT + 20)
        left = subprocess.Popen([sys.executable, str(fake_root / "main.py"), "--port", str(p3)], cwd=str(fake_root),
                                env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        time.sleep(0.8)
        (config.runtime_dir() / "engine.pid").write_text(f"{left.pid} {p3}")
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            assert E.stop_leftover() is True
            left.wait(5)
            (config.runtime_dir() / "engine.pid").write_text(f"{other.pid} 1234")
            assert E.stop_leftover() is False and other.poll() is None      # not ComfyUI: left alone
        finally:
            other.kill()
            left.kill() if left.poll() is None else None
        return "ok"

    @check("generate over the API: websocket progress, batch of 2 saved (never overwriting), cancel, refused jobs")
    def _():
        E.start(timeout=30)
        try:
            prog = []
            out = TMP / "out"
            s = S("checkpoint", model="sdxl_base.safetensors", steps=6)
            s["batch"] = 2
            got = []
            res = generate.run(E.client(), s, E.object_info(), out, "Swale", lambda p, t: prog.append((p, t)),
                               got.append, threading.Event())
            assert len(res) == 2 and len(got) == 2 and all(Path(r.path).read_bytes()[:4] == b"\x89PNG" for r in res)
            assert any("Step 6 of 6" in t for _p, t in prog) and prog[-1][0] == 100.0, prog[-3:]
            assert any("Loading the checkpoint" in t for _p, t in prog)
            s["random_seed"], s["seed"], s["batch"], s["runs"] = False, 42, 1, 2
            res2 = generate.run(E.client(), s, E.object_info(), out, "Swale", lambda *_: None, lambda *_: None,
                                threading.Event())
            assert [r.seed for r in res2] == [42, 43] and len({r.path for r in res + res2}) == 4
            sent = json.loads(subprocess.run(["curl", "-s", f"127.0.0.1:{E.port}/fake/prompts"], capture_output=True,
                                             text=True).stdout or "[]")
            assert sent and sent[-1]["sampler"]["inputs"]["seed"] == 43
            # cancel mid-way
            os.environ["FAKE_COMFY_MODE"] = "slow"
            E.stop()
            E.start(timeout=30)
            ev = threading.Event()
            threading.Timer(0.8, ev.set).start()
            s["per_type"]["checkpoint"]["steps"] = 40
            try:
                generate.run(E.client(), s, E.object_info(), out, "Swale", lambda *_: None, lambda *_: None, ev)
                raise AssertionError("not cancelled")
            except generate.Cancelled:
                pass
            # ComfyUI refuses: an unknown file comes back as plain words
            s["per_type"]["checkpoint"]["model"] = "nope.safetensors"
            try:
                generate.run(E.client(), s, E.object_info(), out, "Swale", lambda *_: None, lambda *_: None, threading.Event())
                raise AssertionError("accepted")
            except generate.GenerateError as e:
                assert "isn't available" in str(e)
        finally:
            os.environ.pop("FAKE_COMFY_MODE", None)
            E.stop()
        return f"{len(res) + len(res2)} pictures"

    # ================================================================ private ComfyUI
    @check("private ComfyUI: newest release + pinned PyTorch build into Swale's folder; models live apart")
    def _():
        zsrc = TMP / "ComfyUI-v0.99.0"
        fake_comfy.make_fake_root(zsrc, with_venv=False)
        (zsrc / "requirements.txt").write_text("comfyui-frontend-package==1.2\ntorch\ntorchsde\ntorchvision>=0.1\n"
                                               "torchaudio\nnumpy>=1.25.0\n# comment\n-e foo\nPillow\n")
        z = TMP / "comfy.zip"
        with zipfile.ZipFile(z, "w") as zf:
            for f in zsrc.rglob("*"):
                if f.is_file():
                    zf.write(f, f"ComfyUI-0.99.0/{f.relative_to(zsrc)}")
        req = private.requirements(zsrc)
        assert req == ["comfyui-frontend-package==1.2", "torchsde", "numpy>=1.25.0", "Pillow"], req
        from swale.addons.official.images import AIImagesAddon
        a = AIImagesAddon()
        calls = []
        old = (private.latest_release, private.fetch, gpu.wheel_version)
        private.latest_release = lambda: ("v0.99.0", "https://example/zip")
        private.fetch = lambda url, dest, progress, cancel, what: (shutil.copy(z, dest), progress(1, 1, "x"))
        gpu.wheel_version = lambda choice, pkg, opener=None: {"torch": "2.14.1", "torchvision": "0.29.1",
                                                               "torchaudio": "2.14.1"}[pkg] + "+" + choice.flavor

        def fake_pip(log, cancel):
            calls.append([list(g) for g in a.pip_groups])
            (config.private_pylib() / "torch").mkdir(parents=True, exist_ok=True)
        a._pip_install = fake_pip
        saved = config.load()
        try:
            prog = []
            a._pending = {"mode": "private", "torch": gpu.TorchChoice("cu130", "PyTorch for NVIDIA (CUDA 13.0)"),
                          "port": PORT, "extra_models": "", "extra_args": ""}
            a.install(lambda p, t: prog.append(t), lambda m: None, threading.Event())
        finally:
            private.latest_release, private.fetch, gpu.wheel_version = old
        assert len(calls) == 1 and len(calls[0]) == 1, calls          # one pip run, so torch can't be swapped
        reqs, extra = calls[0][0]
        assert reqs[:3] == ["torch==2.14.1+cu130", "torchvision==0.29.1+cu130", "torchaudio==2.14.1+cu130"], reqs
        assert "torchsde" in reqs and extra[:2] == ["--index-url", "https://download.pytorch.org/whl/cu130"], extra
        assert (config.private_root() / "main.py").exists() and a.is_installed() and config.problem() == ""
        i = config.install()
        assert i.kind == "private" and config.load()["torch"] == "cu130"
        argv, env, cwd = E.command(8188)
        assert argv[0] == sys.executable and "--base-directory" in argv and str(config.private_data()) in argv
        assert env["PYTHONPATH"] == str(config.private_pylib()) and cwd == str(config.private_root())
        assert (config.private_data() / "models/checkpoints").is_dir()
        # Python changed -> "needs reinstall"
        (config.private_pylib() / ".swale-python").write_text("2.7")
        assert a.runtime_stale() and not a.is_installed() and "Python was updated" in config.problem()
        (config.private_pylib() / ".swale-python").write_text(config.py_tag())
        # removing deletes the copy, keeps the models
        (config.private_data() / "models/checkpoints/mine.safetensors").write_text("x")
        assert "kept" in a.remove_text()
        a.remove()
        assert not config.runtime_dir().exists() and (config.private_data() / "models/checkpoints/mine.safetensors").exists()
        assert not a.is_installed()
        config.save(saved)
        return "ok"

    # ================================================================ add-on install / remove
    @check("install with your own ComfyUI: checks its PyTorch, saves the choice; Remove never touches your ComfyUI")
    def _():
        from swale.addons.official.images import AIImagesAddon
        saved = config.load()
        a = AIImagesAddon()
        shutil.rmtree(config.runtime_dir(), ignore_errors=True)
        assert not a.is_installed()
        a._pending = {"mode": "external", "install": inst, "port": PORT, "extra_models": "", "extra_args": ""}
        log = []
        a.install(lambda *_: None, log.append, threading.Event())
        assert a.is_installed() and config.install().root == str(fake_root)
        assert any("torch 2.99.0+fake cpu" in l for l in log), log
        assert "not touched" in a.remove_text()
        a.remove()
        assert (fake_root / "main.py").exists() and (fake_root / "venv").exists() and not a.is_installed()
        nt = locate.install_from_folder(str(TMP / "ComfyUI_windows_portable"))
        nt2 = locate.ComfyInstall(str(HOME / ".local/share/StabilityMatrix/Packages/ComfyUI"), sys.executable, "x")
        try:
            a.check_external(nt2)      # this test Python has no torch
            raise AssertionError("no torch accepted")
        except RuntimeError as e:
            assert "no PyTorch" in str(e)
        config.save(saved)
        return f"portable python: {Path(nt.python).name if nt else '-'}"

    @check("setup window: offers what was found, another folder, or a private download with the right PyTorch")
    def _():
        from swale.addons.official.images.setup_dialog import SetupDialog
        found = [inst, locate.ComfyInstall("/x/SM/ComfyUI", "", "Stability Matrix · ComfyUI", "stability-matrix")]
        d = SetupDialog(scan=lambda: found, detect_gpu=lambda: gpu.GpuInfo("nvidia", "RTX 4060", (13, 0)))
        pump(app, 1.0, until=lambda: d.torch_choice is not None)
        texts = [r.text() for r, _i in d.found_radios]
        assert texts == ["Use ~/ComfyUI", "Use Stability Matrix · ComfyUI"], texts
        assert d.found_radios[0][0].isChecked() or config.install() is not None
        d.found_radios[0][0].setChecked(True)
        c = d.choose()
        assert c["mode"] == "external" and c["install"].root == inst.root and c["port"] == PORT
        assert "RTX 4060" in d.private_info.text() and "CUDA 13.0" in d.private_info.text() and "No models" in d.private_info.text()
        d.r_private.setChecked(True)
        assert d.choose()["mode"] == "private" and d.choose()["torch"].flavor == "cu130"
        d.r_folder.setChecked(True)
        d.folder.setText(str(TMP))
        assert d.choose()["mode"] == "error"
        d.folder.setText(str(TMP / "ComfyUI_windows_portable"))
        assert d.choose()["install"].kind == "portable"
        d.close()
        d2 = SetupDialog(scan=lambda: [], detect_gpu=lambda: gpu.GpuInfo("amd", "RX 6700", ()))
        pump(app, 1.0, until=lambda: d2.torch_choice is not None)
        labels = [l.text() for l in d2.findChildren(QLabel)]
        assert any("No ComfyUI was found" in t for t in labels)
        assert d2.r_private.isChecked() or sys.platform == "win32"
        d2.close()
        return "ok"

    @check("Add-ons tab: Install asks which ComfyUI first, then installs; Remove text says what's kept")
    def _():
        from swale.addons.official.images import AIImagesAddon
        from swale.ui.addons_tab import AddonsTab
        shutil.rmtree(config.runtime_dir(), ignore_errors=True)
        tab = AddonsTab()
        card = tab.cards["images"]
        assert card.btn.text() == "Install" and "ComfyUI" in tab.addons[1].description
        asked = []

        def ask(parent):
            asked.append(parent)
            card.addon._pending = {"mode": "external", "install": inst, "port": PORT, "extra_models": "",
                                   "extra_args": ""}
            return True
        card.addon.prepare_install = ask
        got = []
        tab.installed.connect(got.append)
        card.install()
        assert pump(app, 20, until=lambda: card.job is None and got), card.state.text()
        assert asked and card.btn.text() == "Remove" and "Installed" in card.badge.text()
        card.addon.prepare_install = lambda parent: False          # Cancel in the setup window
        shutil.rmtree(config.runtime_dir(), ignore_errors=True)
        card.refresh()
        card.install()
        assert card.job is None and card.btn.text() == "Install"
        a = AIImagesAddon()
        a._pending = {"mode": "external", "install": inst, "port": PORT, "extra_models": "", "extra_args": ""}
        a.install(lambda *_: None, lambda *_: None, threading.Event())
        return "ok"

    # ================================================================ the tab
    @check("the tab: teal Swale look, one Start/Stop button with a status line, every setting has a plain hint")
    def _():
        from swale.app import MainWindow
        from swale.settings import Settings
        s = Settings(TMP / "settings.json")
        s.set("img_out_dir", str(TMP / "Pictures"))
        w = MainWindow(settings=s, first_run_prompts=False)
        global WIN
        WIN = w
        titles = w.tab_titles()
        assert "AI Images" in titles and titles.index("AI Images") == titles.index("Add-ons") - 1, titles
        tab = w.pages[titles.index("AI Images")].widget
        global TAB
        TAB = tab
        assert tab.engine_toggle.button.text() == "Start image engine (ComfyUI)" and tab.engine_toggle.state.text() == "Stopped"
        assert tab.btn_gen.objectName() == "bigbutton" and "purple" not in (tab.styleSheet() or "")
        hints = [l.text() for l in tab.findChildren(QLabel) if l.objectName() == "muted"]
        for frag in ("How many refining passes", "How strictly the picture follows", "The starting noise",
                     "Skips the text encoder's last layer", "Anima needs qwen_3_06b_base", "Krea 2: qwen3vl_4b",
                     "Generate starts the engine by itself"):
            assert any(frag in h for h in hints), frag
        assert tab.type.count() == 3 and tab.type.itemText(2) == "Anima"
        assert "start the image engine" in tab.lists_note.text()
        assert tab.where.text().startswith("ComfyUI: ~/ComfyUI"), tab.where.text()
        return f"{len(hints)} hint lines"

    @check("the tab: Start fills the model lists; per-type settings swap; wrong type -> 'Switch to Anima'")
    def _():
        tab = TAB
        tab.toggle_engine()
        assert pump(app, 30, until=lambda: not tab.engine_toggle.busy and E.running())
        assert pump(app, 10, until=lambda: tab.info is not None), tab.lists_note.text()
        assert tab.engine_toggle.button.text() == "Stop image engine (ComfyUI)"
        assert tab.engine_toggle.state.text().startswith("Running · graphics memory in use")
        assert "Found 3 checkpoints" in tab.lists_note.text(), tab.lists_note.text()
        assert tab.ck_model.value() == "sdxl_base.safetensors", tab.ck_model.value()      # first non-Anima file
        tab.steps.setValue(31)
        tab.type.setCurrentIndex(2)                                  # Anima
        assert tab.pages.currentIndex() == 2 and tab.steps.value() == 10 and tab.cfg.value() == 1.0
        assert tab.an_model.value() == "anima-preview2.safetensors" and tab.an_clip.value() == "qwen_3_06b_base.safetensors"
        tab.type.setCurrentIndex(0)
        assert tab.steps.value() == 31                                # remembered
        tab.fpaths = FP
        tab.ck_model.setCurrentIndex(tab.ck_model.findData("anima-preview.safetensors"))
        assert not tab.banner.isHidden() and "Anima" in tab.banner_text.text()
        btn = [b for b in tab.banner.findChildren(QPushButton) if b.text().startswith("Switch to")][0]
        assert btn.text() == "Switch to Anima"
        btn.click()
        assert tab.t == "anima" and tab.an_model.value() == "checkpoints::anima-preview.safetensors"
        assert "(in checkpoints)" in tab.an_model.currentText()
        tab.type.setCurrentIndex(0)
        tab.ck_model.setCurrentIndex(tab.ck_model.findData("sdxl_base.safetensors"))
        assert tab.banner.isHidden(), tab.banner_text.text()
        return "ok"

    @check("the tab: Generate saves pictures to the folder + gallery; settings / presets survive a restart")
    def _():
        tab = TAB
        tab.prompt.setPlainText("a cosy cabin by a lake at sunrise")
        tab.batch.setValue(2)
        tab.generate()
        assert pump(app, 30, until=lambda: not tab.busy), tab.state.text()
        assert tab.state.text().startswith("✔ Saved 2 pictures"), tab.state.text()
        pics = sorted((TMP / "Pictures").glob("Swale_*.png"))
        assert len(pics) == 2 and tab.gal.count() == 2 and tab.btn_last_seed.isEnabled()
        g = json.loads(Path(TMP / "home/.local/share/swale/ai-images-gallery.json").read_text())
        assert len(g) == 2 and g[0]["settings"]["prompt"].startswith("a cosy cabin")
        tab.save_preset("Cabin")
        tab.prompt.setPlainText("something else")
        tab.type.setCurrentIndex(1)
        tab.apply_preset("Cabin")
        assert tab.t == "checkpoint" and tab.prompt.toPlainText().startswith("a cosy cabin")
        tab.reuse(g[0])
        assert not tab.random_seed.isChecked() and tab.seed.text() == str(g[0]["seed"])
        st = json.loads((TMP / "settings.json").read_text())["img_settings"]
        assert st["per_type"]["checkpoint"]["steps"] == 31 and st["type"] == "checkpoint"
        assert json.loads(Path(HOME / ".config/swale/ai-images-presets.json").read_text())["Cabin"]["type"] == "checkpoint"
        return f"{len(pics)} pictures: {pics[0].name}"

    @check("the tab: a missing Anima text encoder is named with its folder + link; nothing downloads by itself")
    def _():
        tab = TAB
        oi = json.loads(json.dumps(OI))
        oi["CLIPLoader"]["input"]["required"]["clip_name"][0] = ["clip_l.safetensors"]
        E._object_info = oi
        tab.info = oi
        tab.type.setCurrentIndex(2)
        tab.an_model.setCurrentIndex(tab.an_model.findData("anima-preview2.safetensors"))
        before = set((MODELS / "text_encoders").iterdir())
        tab.generate()
        assert pump(app, 10, until=lambda: not tab.busy)
        txt = tab.banner_text.text()
        assert not tab.banner.isHidden() and "qwen_3_06b_base.safetensors" in txt and "is missing" in txt, txt
        assert str(MODELS / "text_encoders") in txt and "circlestone-labs/Anima" in txt and "never downloads" in txt
        btns = [b.text() for b in tab.banner.findChildren(QPushButton)]
        assert "Download it for me" in btns and "Open download page" in btns and "Open folder" in btns, btns
        assert set((MODELS / "text_encoders").iterdir()) == before
        assert tab.state.text() == "⚠ Missing file: qwen_3_06b_base.safetensors"
        E._object_info = None
        tab.refresh_lists()
        pump(app, 5, until=lambda: tab.info is not None and tab.info is not oi)
        tab.type.setCurrentIndex(0)
        return "ok"

    @check("the tab: a checkpoint without CLIP fails with a plain tip and a 'Switch to Anima' button")
    def _():
        tab = TAB
        tab.info["CheckpointLoaderSimple"] = OI["CheckpointLoaderSimple"]
        tab.fpaths = {}
        tab.ck_model.fill(wf.file_list(tab.info, "checkpoints"), "anima-preview.safetensors")
        tab.collect()
        tab.generate()
        assert pump(app, 10, until=lambda: not tab.busy)
        assert "'NoneType' object has no attribute 'clone'" in tab.state.text(), tab.state.text()
        assert "no text encoder (CLIP) inside" in tab.banner_text.text()
        assert any(b.text() == "Switch to Anima" for b in tab.banner.findChildren(QPushButton))
        tab.ck_model.setCurrentIndex(tab.ck_model.findData("sdxl_base.safetensors"))
        return "ok"

    @check("the tab: Generate starts a stopped engine (button shows it), Stop frees it, closing Swale always stops it")
    def _():
        tab = TAB
        tab.engine_toggle.toggle()
        assert pump(app, 15, until=lambda: not tab.engine_toggle.busy and not E.running())
        assert tab.engine_toggle.button.text() == "Start image engine (ComfyUI)"
        seen = []
        tab.engine_toggle.button.objectNameChanged.connect(lambda *_: None)
        orig = tab._on_engine
        tab.b.engine.disconnect()
        tab.b.engine.connect(lambda w: (seen.append((w, tab.engine_toggle.button.text())), orig(w),
                                        seen.append(("after", tab.engine_toggle.button.text()))))
        tab.batch.setValue(1)
        tab.generate()
        assert pump(app, 30, until=lambda: not tab.busy), tab.state.text()
        assert seen[1] == ("after", "Starting…") and seen[-1] == ("after", "Stop image engine (ComfyUI)"), seen
        assert E.running() and tab.state.text().startswith("✔ Saved 1 picture")
        pid = E.proc.pid
        WIN.close()
        pump(app, 0.5)
        time.sleep(0.3)
        assert not alive(pid) and not E.running(), "ComfyUI still running after closing Swale"
        return "ok"

    # ================================================================ add-on updates
    @check("add-on package: zip + sha256, installs with a backup, self-check starts the engine; a failing check rolls back")
    def _():
        sys.path.insert(0, str(ROOT / "packaging"))
        import importlib
        mup = importlib.import_module("make-update-packages")
        from swale.addons import official
        from swale.core.components import AddonCodeComponent, all_components
        out = TMP / "pkgs"
        out.mkdir()
        z = mup.addon_package(ROOT / "swale/addons/official/images", out, 1700000000)
        assert z.name == f"swale-addon-images-{json.loads((ROOT / 'swale/addons/official/images/addon.json').read_text())['version']}.zip"
        assert official.inspect_package(z)["id"] == "images"
        names = zipfile.ZipFile(z).namelist()
        assert "images/notes/10-ai-images.md" in names and not any("__pycache__" in n for n in names)
        # a "newer" package: same code, higher version
        newer = out / "swale-addon-images-9.9.9.zip"
        with zipfile.ZipFile(z) as a, zipfile.ZipFile(newer, "w") as b:
            for n in a.namelist():
                data = a.read(n)
                if n == "images/addon.json":
                    m = json.loads(data)
                    m["version"] = "9.9.9"
                    data = json.dumps(m).encode()
                b.writestr(n, data)
        man = official.install_addon_package(newer)
        assert man["version"] == "9.9.9" and official.addon_versions()["images"]["active"] == "9.9.9"
        ok, why = official.run_addon_selftest("images")
        assert ok and why.startswith("engine OK"), why
        comp = AddonCodeComponent("images", "AI Images")
        assert comp.current()[0] == "9.9.9", comp.current()
        # a self-check that fails (ComfyUI won't start) keeps the previous version
        newer2 = out / "swale-addon-images-9.9.10.zip"
        shutil.copy(newer, newer2)
        with zipfile.ZipFile(newer, "r") as a, zipfile.ZipFile(newer2, "w") as b:
            for n in a.namelist():
                data = a.read(n)
                if n == "images/addon.json":
                    m = json.loads(data)
                    m["version"] = "9.9.10"
                    data = json.dumps(m).encode()
                b.writestr(n, data)
        os.environ["FAKE_COMFY_MODE"] = "crash"
        try:
            official.install_addon_package(newer2)
            raise AssertionError("bad update accepted")
        except official.PackageError as e:
            assert "failed its self-check" in str(e) and "previous version was kept" in str(e), e
        finally:
            os.environ.pop("FAKE_COMFY_MODE")
        assert official.addon_versions()["images"]["active"] == "9.9.9"
        official.remove_addon_update("images")
        ids = [c.id for c in all_components()]
        assert "addon-images" in ids and "runtime-images" not in ids and "runtime-tts" in ids, ids
        import hashlib
        return f"{z.name} {z.stat().st_size / 1000:.0f} kB sha256 {hashlib.sha256(z.read_bytes()).hexdigest()[:12]}…"

    @check("manual: AI Images pages appear while installed (engine, install, models, settings, troubleshooting)")
    def _():
        from swale.addons.official import official_addons
        from swale.core import manual
        html = manual.page_html("linux", addon_dirs=manual.addon_note_dirs(official_addons()))
        for anchor in ("ai-images", "ai-images-engine", "ai-images-install", "ai-images-models", "ai-images-anima",
                       "ai-images-settings", "ai-images-troubleshooting", "ai-images-wrong-type"):
            assert f'id="{anchor}"' in html, anchor
        assert "Start image engine (ComfyUI)" in html and "qwen_3_06b_base.safetensors" in html
        assert "~/.local/share/StabilityMatrix" in html and "ComfyUI Desktop" not in html.split("ai-images-install")[1][:300]
        win = manual.page_html("win32", addon_dirs=manual.addon_note_dirs(official_addons()))
        assert "ComfyUI Desktop" in win and "D:\\AI\\StabilityMatrix-win-x64" in win
        return f"{len(html) // 1000} kB manual"

    @check("Notes tab quick tips zoom: Ctrl+wheel, Ctrl +/-, Ctrl+0, remembered")
    def _():
        from swale.settings import Settings
        from swale.ui.notes_tab import NotesTab
        s = Settings(TMP / "notes-settings.json")
        n = NotesTab(s)
        n.resize(600, 400)
        n.show()
        assert "10.5pt" in n.tip_labels[0].styleSheet()
        ev = QWheelEvent(QPoint(10, 10), QPoint(10, 10), QPoint(0, 0), QPoint(0, 120), Qt.NoButton,
                         Qt.ControlModifier, Qt.ScrollPhase.NoScrollPhase, False)
        app.sendEvent(n, ev)
        app.sendEvent(n, ev)
        assert n.zoom == 2 and "12.5pt" in n.tip_labels[-1].styleSheet() and "12.5pt" in n.tips_title.styleSheet()
        n.set_zoom(n.zoom - 1)
        assert s.get("notes_zoom") == 1
        n2 = NotesTab(s)
        assert n2.zoom == 1 and "11.5pt" in n2.tip_labels[0].styleSheet()
        n.set_zoom(0)
        assert "10.5pt" in n.tip_labels[0].styleSheet()
        n.set_zoom(99)
        assert n.zoom == NotesTab.ZOOM_MAX
        assert len(n.findChildren(QPushButton)) == 1
        n.close()
        return "ok"

    # ================================================================ a real ComfyUI (optional)
    @check("real ComfyUI accepts all three graphs (placeholder model files; validation only)")
    def _():
        if not ((REAL_COMFY / "main.py").exists() and REAL_PY.exists()):
            return "skipped (no real ComfyUI on this machine)"
        saved = config.load()
        extra = TMP / "realmodels"
        for sub, name in (("checkpoints", "placeholder_sdxl.safetensors"), ("diffusion_models", "anima-placeholder.safetensors"),
                          ("diffusion_models", "krea2-placeholder.safetensors"), ("text_encoders", "qwen_3_06b_base.safetensors"),
                          ("text_encoders", "qwen3vl_4b_fp8_scaled.safetensors"), ("vae", "qwen_image_vae.safetensors"),
                          ("loras", "placeholder_lora.safetensors")):
            write_safetensors(extra / sub / name, ["x"])
        ri = locate.ComfyInstall(str(REAL_COMFY), str(REAL_PY), "real ComfyUI", "folder")
        env_args = os.environ.pop("FAKE_COMFY_ARGS", None)
        config.save({"install": ri.to_dict(), "mode": "external", "port": free_port(8290), "extra_models": str(extra),
                     "extra_args": "--cpu"})
        out = []
        try:
            E.start(timeout=240)
            info = E.object_info(refresh=True)
            fp = E.folder_paths(refresh=True)
            assert str(extra / "checkpoints") in fp.get("checkpoints", []), fp.get("checkpoints")
            c = E.client()
            cases = {
                "checkpoint": S("checkpoint", model="placeholder_sdxl.safetensors", vae="qwen_image_vae.safetensors",
                                loras=[{"on": True, "name": "placeholder_lora.safetensors", "strength": 0.7}]),
                "diffusion": S("diffusion", model="krea2-placeholder.safetensors"),
                "anima": S("anima", model="anima-placeholder.safetensors",
                           loras=[{"on": True, "name": "placeholder_lora.safetensors", "strength": 0.8}]),
            }
            for t, s in cases.items():
                s = wf.normalize(s)
                assert not models.missing_files(s, info), (t, models.missing_files(s, info))
                g = wf.build_graph(s, 5, info)
                assert wf.validate(g, info) == [], (t, wf.validate(g, info))
                pid = c.queue_prompt(g)               # raises ComfyError if ComfyUI rejects the graph
                out.append(f"{t}: accepted")
                try:
                    generate._follow(c, pid, s, lambda *_: None, threading.Event(), "", 0, 1)
                except generate.GenerateError as e:  # expected: the weights are placeholders
                    out[-1] += " (then failed on the placeholder weights, as expected)"
                    assert str(e)
            # and a wrong file is refused by ComfyUI itself, explained in plain words
            bad = wf.build_graph(wf.normalize(S("checkpoint", model="nope.safetensors")), 5, info)
            try:
                c.queue_prompt(bad)
                raise AssertionError("ComfyUI accepted a missing file")
            except Exception as e:  # noqa: BLE001
                assert "Value not in list" in wf.describe_node_errors(getattr(e, "data", {}))
            pid = E.proc.pid
        finally:
            E.stop()
            config.save(saved)
            if env_args:
                os.environ["FAKE_COMFY_ARGS"] = env_args
        assert not alive(pid)
        return "; ".join(out)

    passed = sum(1 for r in results if r[1])
    print(f"\n{passed}/{len(results)} passed")
    for name, ok, info in results:
        if not ok:
            print(f"FAILED: {name}\n{info}")
    shutil.rmtree(TMP, ignore_errors=True)
    return 0 if passed == len(results) else 1


WIN = None
TAB = None

if __name__ == "__main__":
    raise SystemExit(main())
