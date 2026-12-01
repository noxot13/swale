"""Model types, their sensible defaults, and the ComfyUI graphs (API format) Swale sends.

Three model types:

* ``checkpoint`` - one all-in-one file (SDXL / Pony / Illustrious / SD 1.5): CheckpointLoaderSimple
  -> LoRAs (LoraLoader, model + CLIP) -> CLIP skip (CLIPSetLastLayer) -> KSampler; optional VAE file.
* ``diffusion``  - Krea 2 / Flux style: UNETLoader + CLIPLoader (or DualCLIPLoader for two text
  encoders, e.g. Flux) + VAELoader; model-only LoRAs.
* ``anima``      - CircleStone Labs' Anima: UNETLoader + CLIPLoader(qwen_3_06b_base, type
  ``stable_diffusion``) + VAELoader(qwen_image_vae); model-only LoRAs; no CLIP skip.

On top of any type, a job can start from an existing picture:

* ``txt2img``  - from empty noise (EmptyLatentImage), the usual way;
* ``img2img``  - from your picture (LoadImage -> VAEEncode), changed as much as "Change strength" says;
* ``inpaint``  - only a painted area is made again (LoadImageMask -> GrowMask -> SetLatentNoiseMask), and
  the result is pasted back onto the untouched original (ImageCompositeMasked).

and an optional hires pass (ImageScale [+ an upscale model] -> VAEEncode -> a second KSampler) makes the
picture bigger and sharper, optionally keeping the un-upscaled one too (PreviewImage "basepreview").

Everything here is plain data + pure functions, so the tests can check every graph against a
real ComfyUI's /object_info without a GPU.
"""
from __future__ import annotations

import copy
import random
import re

TYPES = ("checkpoint", "diffusion", "anima")
TYPE_LABELS = {
    "checkpoint": "Checkpoint (SDXL / Pony / Illustrious / SD 1.5)",
    "diffusion": "Diffusion model (Krea 2 / Flux style)",
    "anima": "Anima",
}
TYPE_HELP = {
    "checkpoint": "One file that holds everything (model, text encoder, VAE). Most models on Civitai are "
                  "this kind. Files go in ComfyUI's models/checkpoints folder.",
    "diffusion": "The image model alone, plus a separate text encoder and VAE file. Krea 2 and Flux "
                 "work like this. The model goes in models/diffusion_models.",
    "anima": "CircleStone Labs' anime / illustration model. It needs its own text encoder "
             "(qwen_3_06b_base) and the Qwen-Image VAE next to the model file.",
}

CKPT_NEG = "lowres, bad anatomy, bad hands, worst quality, low quality, blurry, watermark, text"
ANIMA_NEG = ("worst quality, low quality, score_1, score_2, score_3, artist name, blurry, jpeg artifacts, "
             "chromatic aberration")

MAX_LORAS = 4


def _loras():
    return [{"on": False, "name": "", "strength": 1.0} for _ in range(MAX_LORAS)]


# Per-type settings. Each type remembers its own copy; switching types swaps them.
DEFAULTS: dict[str, dict] = {
    "checkpoint": {"model": "", "vae": "", "clip_skip": -2, "prediction": "auto", "steps": 28, "cfg": 6.0, "sampler": "dpmpp_2m",
                   "scheduler": "karras", "width": 832, "height": 1216, "negative": CKPT_NEG, "hires_steps": 15,
                   "loras": _loras()},
    "diffusion": {"model": "", "weight_dtype": "default", "clip": "qwen3vl_4b_fp8_scaled.safetensors", "clip2": "",
                  "clip_type": "krea2", "vae": "qwen_image_vae.safetensors", "guidance": 3.5, "steps": 24,
                  "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "width": 832, "height": 1216,
                  "negative": "", "hires_steps": 8, "loras": _loras()},
    "anima": {"model": "", "clip": "qwen_3_06b_base.safetensors", "vae": "qwen_image_vae.safetensors",
              "steps": 10, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "width": 832, "height": 1216,
              "negative": "", "hires_steps": 6, "loras": _loras()},
}
# Settings shared by every type.
COMMON = {"type": "checkpoint", "prompt": "", "seed": 0, "random_seed": True, "batch": 1, "runs": 1,
          # start from: "txt2img" (nothing), "img2img" (a picture) or "inpaint" (a picture + painted mask)
          "mode": "txt2img", "init_image": "", "mask_image": "", "i2i_denoise": 0.6, "inpaint_denoise": 0.85,
          "mask_grow": 8,
          # hires pass (bigger + sharper); off by default
          "hires_on": False, "hires_scale": 1.5, "hires_denoise": 0.35, "hires_upscaler": "",
          "hires_method": "lanczos", "keep_base": True}
MODES = ("txt2img", "img2img", "inpaint")
MODE_LABELS = {"txt2img": "Nothing (a new picture)", "img2img": "A picture (image to image)",
               "inpaint": "A picture, only a painted area (inpainting)"}
HIRES_METHODS = ["lanczos", "bicubic", "bilinear", "area", "nearest-exact"]
MAX_SIDE = 2048            # img2img / inpaint input pictures bigger than this are shrunk to fit

SIZE_PRESETS = [
    ("Square 1024 × 1024", 1024, 1024), ("Portrait 832 × 1216", 832, 1216), ("Landscape 1216 × 832", 1216, 832),
    ("Portrait 896 × 1152", 896, 1152), ("Landscape 1152 × 896", 1152, 896), ("Tall 768 × 1344", 768, 1344),
    ("Wide 1344 × 768", 1344, 768), ("Krea 2:3 832 × 1248", 832, 1248),
    ("SD 1.5 512 × 512", 512, 512), ("SD 1.5 512 × 768", 512, 768), ("SD 1.5 768 × 512", 768, 512),
]

# Files the non-checkpoint types need, with where they come from. Shown when one is missing -
# Swale never downloads a model unless you press "Download it for me".
KNOWN_FILES = {
    "qwen_3_06b_base.safetensors": {
        "what": "Anima's text encoder", "folder": "text_encoders", "size": "about 1.2 GB",
        "url": "https://huggingface.co/circlestone-labs/Anima/resolve/main/split_files/text_encoders/"
               "qwen_3_06b_base.safetensors"},
    "qwen_image_vae.safetensors": {
        "what": "the Qwen-Image VAE (used by Anima and Krea 2)", "folder": "vae", "size": "about 250 MB",
        "url": "https://huggingface.co/circlestone-labs/Anima/resolve/main/split_files/vae/qwen_image_vae.safetensors"},
    "qwen3vl_4b_fp8_scaled.safetensors": {
        "what": "Krea 2's text encoder", "folder": "text_encoders", "size": "about 5.2 GB",
        "url": "https://huggingface.co/Comfy-Org/Krea-2/resolve/main/text_encoders/qwen3vl_4b_fp8_scaled.safetensors"},
    "clip_l.safetensors": {
        "what": "Flux's first text encoder (CLIP-L)", "folder": "text_encoders", "size": "about 250 MB",
        "url": "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/clip_l.safetensors"},
    "t5xxl_fp8_e4m3fn.safetensors": {
        "what": "Flux's second text encoder (T5-XXL, fp8)", "folder": "text_encoders", "size": "about 4.9 GB",
        "url": "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/t5xxl_fp8_e4m3fn.safetensors"},
    "sdxl_vae.safetensors": {
        "what": "the SDXL VAE (optional for SDXL / Pony / Illustrious)", "folder": "vae", "size": "about 330 MB",
        "url": "https://huggingface.co/stabilityai/sdxl-vae/resolve/main/sdxl_vae.safetensors"},
}
ANIMA_PAGE = "https://huggingface.co/circlestone-labs/Anima"
CKPT_PREFIX = "checkpoints::"          # an Anima file that sits in models/checkpoints

# folder (ComfyUI's name) -> the node + input that lists it
LISTS = {
    "checkpoints": ("CheckpointLoaderSimple", "ckpt_name"),
    "diffusion_models": ("UNETLoader", "unet_name"),
    "text_encoders": ("CLIPLoader", "clip_name"),
    "vae": ("VAELoader", "vae_name"),
    "loras": ("LoraLoader", "lora_name"),
    "upscale_models": ("UpscaleModelLoader", "model_name"),
}
GGUF_LIST = ("UnetLoaderGGUF", "unet_name")      # ComfyUI-GGUF custom node: .gguf model files
UPLOAD_NODES = {"LoadImage", "LoadImageMask"}      # their file list is ComfyUI's input folder (uploaded)


def defaults_for(t: str) -> dict:
    return copy.deepcopy(DEFAULTS.get(t, DEFAULTS["checkpoint"]))


def fresh_settings() -> dict:
    s = copy.deepcopy(COMMON)
    s["per_type"] = {t: defaults_for(t) for t in TYPES}
    return s


def normalize(s: dict | None) -> dict:
    """Fill gaps in stored settings (older or hand-edited) with defaults."""
    out = fresh_settings()
    if not isinstance(s, dict):
        return out
    for k in COMMON:
        if k in s:
            out[k] = s[k]
    if out["type"] not in TYPES:
        out["type"] = "checkpoint"
    if out["mode"] not in MODES:
        out["mode"] = "txt2img"
    pt = s.get("per_type") if isinstance(s.get("per_type"), dict) else {}
    for t in TYPES:
        if isinstance(pt.get(t), dict):
            for k, v in pt[t].items():
                if k in out["per_type"][t]:
                    out["per_type"][t][k] = v
        loras = out["per_type"][t].get("loras")
        if not isinstance(loras, list):
            loras = []
        loras = [l for l in loras if isinstance(l, dict)][:MAX_LORAS]
        while len(loras) < MAX_LORAS:
            loras.append({"on": False, "name": "", "strength": 1.0})
        out["per_type"][t]["loras"] = [{"on": bool(l.get("on")), "name": str(l.get("name") or ""),
                                        "strength": float(l.get("strength", 1.0) or 0)} for l in loras]
    for k in s:
        if k not in out and k not in ("per_type",):
            out[k] = s[k]
    return out


def snap(v, step: int = 16, lo: int = 64, hi: int = 8192) -> int:
    try:
        v = int(round(float(v) / step) * step)
    except (TypeError, ValueError):
        v = 1024
    return max(lo, min(hi, v))


def new_seed() -> int:
    return random.randint(0, 2 ** 48)


def combo(info: dict, node: str, inp: str) -> list | None:
    """The allowed values of a dropdown input (e.g. the checkpoint file list) in /object_info."""
    try:
        spec = info[node]["input"]
        e = spec.get("required", {}).get(inp) or spec.get("optional", {}).get(inp)
    except (KeyError, TypeError, AttributeError):
        return None
    if not e:
        return None
    if isinstance(e[0], list):
        return list(e[0])
    if e[0] == "COMBO" and len(e) > 1 and isinstance(e[1], dict):
        return list(e[1].get("options") or [])
    return None


def file_list(info: dict, folder: str) -> list[str]:
    node, inp = LISTS[folder]
    return combo(info, node, inp) or []


def diffusion_files(info: dict) -> list[str]:
    """diffusion_models, plus .gguf files when the ComfyUI-GGUF node is installed."""
    out = list(file_list(info, "diffusion_models"))
    out += [g for g in (combo(info, *GGUF_LIST) or []) if g not in out]
    return out


def anima_models(info: dict) -> list[str]:
    """Anima model files: everything in diffusion_models, plus files in checkpoints whose name says
    Anima (those load with CheckpointLoaderSimple, using only the model part)."""
    out = list(diffusion_files(info))
    out += [CKPT_PREFIX + c for c in file_list(info, "checkpoints") if re.search(r"anima", c, re.I)]
    return out


# ---- which files fit which dropdown (by name; "Show all files" turns this off) ---------------
_NOT_CKPT = r"anima|flux|krea|qwen|wan2|wan_|hunyuan|ltx|cosmos|hidream|lumina|chroma|\.gguf$"
_FILTERS = {
    # (type, role): (keep pattern, drop pattern)
    ("checkpoint", "model"): (None, _NOT_CKPT),
    ("checkpoint", "vae"): (None, r"qwen|flux|^ae\.|wan|hunyuan|ltx|cosmos"),
    ("diffusion", "model"): (None, r"anima"),
    ("diffusion", "vae"): (None, r"sdxl|sd15|sd_1|vae-ft-mse|kl-f8-anime|orangemix|blessed"),
    ("anima", "model"): (r"anima", None),
    ("anima", "clip"): (r"qwen_?3_?0?6b|qwen3[_-]0\.?6b", None),
    ("anima", "vae"): (r"qwen", None),
}
_CLIP_BY_TYPE = {   # diffusion text encoders by "Text encoder type"
    "krea2": r"qwen3vl|qwen_?3_?vl|krea",
    "flux": r"clip_l|t5|umt5|flux",
    "qwen_image": r"qwen_?2\.?5|qwen.*vl",
    "hidream": r"clip_[lg]|t5|llama",
    "sd3": r"clip_[lg]|t5",
    "wan": r"umt5",
    "lumina2": r"gemma",
}
_VAE_BY_TYPE = {"krea2": r"qwen", "qwen_image": r"qwen", "flux": r"^ae\b|flux|ae\.safetensors", "wan": r"wan"}


def filter_files(names: list[str] | None, t: str, role: str, clip_type: str = "") -> list[str] | None:
    """The files that fit this dropdown, judged by name. Never hides everything: when nothing
    matches, the whole list comes back (an odd name shouldn't make a file unusable)."""
    if names is None:
        return None
    keep, drop = _FILTERS.get((t, role), (None, None))
    if t == "diffusion" and role == "clip":
        keep = _CLIP_BY_TYPE.get(clip_type or "")
        drop = r"qwen_?3_?0?6b"         # Anima's encoder
    if t == "diffusion" and role == "vae" and clip_type in _VAE_BY_TYPE:
        keep = _VAE_BY_TYPE[clip_type]
    out = [n for n in names
           if (keep is None or re.search(keep, strip_prefix(n), re.I))
           and (drop is None or not re.search(drop, strip_prefix(n), re.I))]
    return out if out else list(names)


# ---- v-prediction ------------------------------------------------------------------------------
PREDICTIONS = ("auto", "eps", "v_prediction", "v_prediction_zsnr")
PREDICTION_LABELS = {"auto": "Auto (from the file name)", "eps": "eps (most models)",
                     "v_prediction": "v-prediction (v-pred models)",
                     "v_prediction_zsnr": "v-prediction + zero terminal SNR"}


def prediction_for(p: dict) -> str:
    """What the checkpoint predicts. "auto" reads the name: …vpred… / …v-pred… → v_prediction."""
    v = str(p.get("prediction") or "auto")
    if v != "auto":
        return v if v in PREDICTIONS else "eps"
    name = strip_prefix(str(p.get("model") or ""))
    if re.search(r"v[-_ ]?pred", name, re.I):
        return "v_prediction_zsnr" if re.search(r"zsnr|ztsnr", name, re.I) else "v_prediction"
    return "eps"


def is_gguf(name: str) -> bool:
    return str(name or "").lower().endswith(".gguf")


def strip_prefix(name: str) -> str:
    return name[len(CKPT_PREFIX):] if name.startswith(CKPT_PREFIX) else name


def _lora_chain(g: dict, loras: list, model, clip=None):
    for i, l in enumerate(loras or []):
        if not (l.get("on") and l.get("name")):
            continue
        nid = f"lora{i + 1}"
        if clip is not None:
            g[nid] = {"class_type": "LoraLoader", "inputs": {"model": model, "clip": clip, "lora_name": l["name"],
                                                             "strength_model": float(l["strength"]),
                                                             "strength_clip": float(l["strength"])}}
            model, clip = [nid, 0], [nid, 1]
        else:
            g[nid] = {"class_type": "LoraLoaderModelOnly",
                      "inputs": {"model": model, "lora_name": l["name"], "strength_model": float(l["strength"])}}
            model = [nid, 0]
    return model, clip


def build_graph(s: dict, seed: int, info: dict | None = None, preview: bool = True,
                prefix: str = "Swale", inputs: dict | None = None) -> dict:
    """The API-format graph for one run of the current settings (``s`` = normalized settings).

    ``inputs`` (image to image / inpainting): {"image": name in ComfyUI's input folder, "mask": the
    same for the painted mask, "size": (w, h) of that picture}."""
    t = s["type"]
    p = s["per_type"][t]
    g: dict = {}
    has_device = bool(info and combo(info, "CLIPLoader", "device"))
    if t == "checkpoint":
        g["ckpt"] = {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": p["model"]}}
        model, clip, vae = ["ckpt", 0], ["ckpt", 1], ["ckpt", 2]
        if p.get("vae"):
            g["vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": p["vae"]}}
            vae = ["vae", 0]
        model, clip = _lora_chain(g, p.get("loras"), model, clip)
        pred = prediction_for(p)
        if pred != "eps":
            g["sampling"] = {"class_type": "ModelSamplingDiscrete",
                             "inputs": {"model": model, "sampling": "v_prediction",
                                        "zsnr": pred == "v_prediction_zsnr"}}
            model = ["sampling", 0]
        skip = int(p.get("clip_skip") or 0)
        if skip < 0:
            g["clipskip"] = {"class_type": "CLIPSetLastLayer", "inputs": {"clip": clip, "stop_at_clip_layer": skip}}
            clip = ["clipskip", 0]
    elif t == "diffusion":
        if is_gguf(p["model"]):
            g["unet"] = {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": p["model"]}}
        else:
            g["unet"] = {"class_type": "UNETLoader",
                         "inputs": {"unet_name": p["model"], "weight_dtype": p.get("weight_dtype") or "default"}}
        if p.get("clip2"):
            g["clip"] = {"class_type": "DualCLIPLoader",
                         "inputs": {"clip_name1": p["clip"], "clip_name2": p["clip2"], "type": p.get("clip_type") or "flux"}}
            if info and combo(info, "DualCLIPLoader", "device"):
                g["clip"]["inputs"]["device"] = "default"
        else:
            g["clip"] = {"class_type": "CLIPLoader", "inputs": {"clip_name": p["clip"], "type": p.get("clip_type") or "krea2"}}
            if has_device:
                g["clip"]["inputs"]["device"] = "default"
        g["vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": p["vae"]}}
        model, clip, vae = ["unet", 0], ["clip", 0], ["vae", 0]
        model, _ = _lora_chain(g, p.get("loras"), model)
    else:  # anima
        name = p["model"]
        if name.startswith(CKPT_PREFIX):
            g["model"] = {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": strip_prefix(name)}}
        elif is_gguf(name):
            g["model"] = {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": name}}
        else:
            g["model"] = {"class_type": "UNETLoader", "inputs": {"unet_name": name, "weight_dtype": "default"}}
        g["clip"] = {"class_type": "CLIPLoader", "inputs": {"clip_name": p["clip"], "type": "stable_diffusion"}}
        if has_device:
            g["clip"]["inputs"]["device"] = "default"
        g["vae"] = {"class_type": "VAELoader", "inputs": {"vae_name": p["vae"]}}
        model, clip, vae = ["model", 0], ["clip", 0], ["vae", 0]
        model, _ = _lora_chain(g, p.get("loras"), model)

    g["pos"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": clip, "text": s.get("prompt", "")}}
    positive = ["pos", 0]
    if t == "diffusion" and (p.get("clip_type") == "flux" or p.get("clip2")) and info and "FluxGuidance" in info:
        g["guidance"] = {"class_type": "FluxGuidance", "inputs": {"conditioning": positive,
                                                                  "guidance": float(p.get("guidance", 3.5))}}
        positive = ["guidance", 0]
    neg = (p.get("negative") or "").strip()
    if t == "checkpoint" or neg:
        g["neg"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": clip, "text": p.get("negative") or ""}}
    else:   # an empty negative = "zeroed" conditioning, like ComfyUI's own Krea / Anima templates
        g["neg"] = {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["pos", 0]}}
    mode = s.get("mode") or "txt2img"
    batch = max(1, int(s.get("batch", 1)))
    if mode != "txt2img" and not (inputs and inputs.get("image")):
        raise ValueError("Pick a starting picture first.")
    if mode == "inpaint" and not inputs.get("mask"):
        raise ValueError("Paint the area to change first.")
    denoise = 1.0
    if mode == "txt2img":
        g["latent"] = {"class_type": "EmptyLatentImage", "inputs": {"width": snap(p["width"], 8),
                                                                   "height": snap(p["height"], 8),
                                                                   "batch_size": batch}}
        latent = ["latent", 0]
    else:
        g["src"] = {"class_type": "LoadImage", "inputs": {"image": inputs["image"]}}
        g["encode"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["src", 0], "vae": vae}}
        latent = ["encode", 0]
        denoise = float(s.get("i2i_denoise", 0.6))
        if mode == "inpaint":
            g["srcmask"] = {"class_type": "LoadImageMask", "inputs": {"image": inputs["mask"], "channel": "red"}}
            mask = ["srcmask", 0]
            grow = int(s.get("mask_grow", 8) or 0)
            if grow:
                g["grow"] = {"class_type": "GrowMask", "inputs": {"mask": mask, "expand": grow,
                                                                  "tapered_corners": True}}
                mask = ["grow", 0]
            g["noisemask"] = {"class_type": "SetLatentNoiseMask", "inputs": {"samples": latent, "mask": mask}}
            latent = ["noisemask", 0]
            denoise = float(s.get("inpaint_denoise", 0.85))
        if batch > 1:
            g["repeat"] = {"class_type": "RepeatLatentBatch", "inputs": {"samples": latent, "amount": batch}}
            latent = ["repeat", 0]
    g["sampler"] = {"class_type": "KSampler", "inputs": {
        "model": model, "seed": int(seed) % (2 ** 64), "steps": int(p["steps"]), "cfg": float(p["cfg"]),
        "sampler_name": p["sampler"], "scheduler": p["scheduler"], "positive": positive,
        "negative": ["neg", 0], "latent_image": latent, "denoise": round(max(0.01, min(1.0, denoise)), 3)}}
    g["decode"] = {"class_type": "VAEDecode", "inputs": {"samples": ["sampler", 0], "vae": vae}}
    image = ["decode", 0]
    if mode == "inpaint":     # paste only the painted area back onto the untouched original
        g["composite"] = {"class_type": "ImageCompositeMasked", "inputs": {
            "destination": ["src", 0], "source": image, "x": 0, "y": 0, "resize_source": False, "mask": mask}}
        image = ["composite", 0]
    if s.get("hires_on"):
        bw, bh = base_size(s, inputs)
        w, h = hires_size(bw, bh, s.get("hires_scale", 1.5))
        if s.get("keep_base", True):
            g["basepreview"] = {"class_type": "PreviewImage", "inputs": {"images": image}}
        if s.get("hires_upscaler"):
            g["up_loader"] = {"class_type": "UpscaleModelLoader", "inputs": {"model_name": s["hires_upscaler"]}}
            g["upscale"] = {"class_type": "ImageUpscaleWithModel", "inputs": {"upscale_model": ["up_loader", 0],
                                                                             "image": image}}
            image = ["upscale", 0]
        method = s.get("hires_method") if s.get("hires_method") in HIRES_METHODS else "lanczos"
        g["resize"] = {"class_type": "ImageScale", "inputs": {"image": image, "upscale_method": method,
                                                             "width": w, "height": h, "crop": "disabled"}}
        g["encode2"] = {"class_type": "VAEEncode", "inputs": {"pixels": ["resize", 0], "vae": vae}}
        g["sampler2"] = {"class_type": "KSampler", "inputs": {
            "model": model, "seed": (int(seed) + 1) % (2 ** 64), "steps": int(p.get("hires_steps") or 8),
            "cfg": float(p["cfg"]), "sampler_name": p["sampler"], "scheduler": p["scheduler"],
            "positive": positive, "negative": ["neg", 0], "latent_image": ["encode2", 0],
            "denoise": round(max(0.01, min(1.0, float(s.get("hires_denoise", 0.35)))), 3)}}
        g["decode2"] = {"class_type": "VAEDecode", "inputs": {"samples": ["sampler2", 0], "vae": vae}}
        image = ["decode2", 0]
    if preview:   # ComfyUI keeps it in its temp folder; Swale copies the picture to your save folder
        g["save"] = {"class_type": "PreviewImage", "inputs": {"images": image}}
    else:
        g["save"] = {"class_type": "SaveImage", "inputs": {"images": image, "filename_prefix": prefix}}
    return g


def base_size(s: dict, inputs: dict | None = None) -> tuple[int, int]:
    """The size of the first pass: the Size setting, or the starting picture's size."""
    if (s.get("mode") or "txt2img") != "txt2img" and inputs and inputs.get("size"):
        w, h = inputs["size"]
        return int(w), int(h)
    p = s["per_type"][s["type"]]
    return snap(p["width"], 8), snap(p["height"], 8)


def hires_size(w: int, h: int, scale) -> tuple[int, int]:
    try:
        f = max(1.0, min(4.0, float(scale)))
    except (TypeError, ValueError):
        f = 1.5
    return snap(w * f, 8, hi=16384), snap(h * f, 8, hi=16384)


def fit_size(w: int, h: int, max_side: int = MAX_SIDE) -> tuple[int, int]:
    """A starting picture's working size: shrunk to fit max_side, both sides a multiple of 8."""
    w, h = max(8, int(w)), max(8, int(h))
    f = min(1.0, max_side / max(w, h))
    return max(64, int(w * f) // 8 * 8), max(64, int(h * f) // 8 * 8)


NICE_NODES = {"ckpt": "Checkpoint", "vae": "VAE", "clipskip": "CLIP skip", "unet": "Diffusion model",
              "model": "Anima model", "clip": "Text encoder", "pos": "Prompt", "neg": "Negative prompt",
              "latent": "Image size", "sampler": "Sampler", "decode": "VAE decode", "save": "Save",
              "guidance": "Flux guidance", "src": "Starting picture", "srcmask": "Painted area",
              "grow": "Painted area (grown)", "encode": "Starting picture (encode)",
              "noisemask": "Painted area (mask)", "repeat": "Batch copies", "composite": "Paste back",
              "basepreview": "Base picture", "up_loader": "Upscale model", "upscale": "Upscale model",
              "resize": "Hires resize", "encode2": "Hires encode", "sampler2": "Hires sampler",
              "decode2": "Hires decode"}


def nice_node(nid: str) -> str:
    if nid.startswith("lora"):
        return "LoRA " + nid[4:]
    return NICE_NODES.get(nid, nid)


def validate(graph: dict, info: dict) -> list[str]:
    """Check a graph against /object_info the way ComfyUI would before running it: every node
    exists, required inputs are there, dropdown values are allowed and links point at real
    outputs. Returns plain-language problems ([] = fine)."""
    probs: list[str] = []
    for nid, node in graph.items():
        ct = node.get("class_type")
        spec = info.get(ct)
        if not spec:
            probs.append(f"{nice_node(nid)}: this ComfyUI has no '{ct}' node - update ComfyUI.")
            continue
        req = (spec.get("input") or {}).get("required", {}) or {}
        opt = (spec.get("input") or {}).get("optional", {}) or {}
        inputs = node.get("inputs", {})
        for name in req:
            if name not in inputs:
                probs.append(f"{nice_node(nid)}: missing input '{name}'.")
        for name, val in inputs.items():
            e = req.get(name) or opt.get(name)
            if e is None:
                continue
            if isinstance(val, list) and len(val) == 2 and isinstance(val[0], str):
                src = graph.get(val[0])
                if not src:
                    probs.append(f"{nice_node(nid)}: '{name}' is linked to a missing node.")
                    continue
                outs = (info.get(src.get("class_type")) or {}).get("output") or []
                if not isinstance(val[1], int) or val[1] >= len(outs):
                    probs.append(f"{nice_node(nid)}: '{name}' is linked to an output that doesn't exist.")
                    continue
                want = e[0] if isinstance(e[0], str) else None
                if want and want != "*" and outs[val[1]] != want and "," not in want:
                    probs.append(f"{nice_node(nid)}: '{name}' needs {want}, got {outs[val[1]]}.")
                continue
            if ct in UPLOAD_NODES and name == "image":
                continue                      # an uploaded picture: ComfyUI checks the file itself
            choices = combo(info, ct, name)
            if choices is not None and val not in choices:
                probs.append(f"{nice_node(nid)}: '{val}' isn't available for {name}.")
    return probs


def hint_for(msg: str, t: str) -> str:
    """Turn a ComfyUI error into a plain-language tip (or "")."""
    m = msg or ""
    if re.search(r"out of memory|CUDA error: out of memory|HIP out of memory|allocate", m, re.I):
        return "Your graphics card ran out of memory. Try a smaller size, batch size 1, or fewer LoRAs."
    if re.search(r"'NoneType' object has no attribute 'clone'|clip input is invalid: None|"
                 r"'NoneType' object has no attribute 'tokenize'", m):
        return ("This file has no text encoder (CLIP) inside, so it isn't an all-in-one checkpoint. "
                "If it's Anima, switch Model type to Anima; if it's Krea 2 or Flux, use "
                "Diffusion model.")
    if t == "checkpoint":
        if re.search(r"size mismatch|shape|mat1 and mat2", m, re.I):
            return ("Something doesn't match the checkpoint's base model. Check the LoRAs (SDXL / Pony / "
                    "Illustrious LoRAs don't work on SD 1.5 and the other way round) and try the "
                    "checkpoint's own VAE.")
        if re.search(r"could not detect model type|deserializ|header too|invalid load key|unexpected eof", m, re.I):
            return ("This file isn't a usable checkpoint - it may be a broken download, or a model-only "
                    "file (those use Diffusion model or Anima).")
    if t == "anima" and re.search(r"size mismatch|shape|mat1 and mat2", m, re.I):
        return ("Something doesn't match Anima: the text encoder must be qwen_3_06b_base, the VAE "
                "qwen_image_vae, and LoRAs must be Anima LoRAs.")
    if t == "diffusion":
        if re.search(r"krea2", m, re.I):
            return "Krea 2 needs a newer ComfyUI (one with the 'krea2' text encoder type). Update ComfyUI."
        if re.search(r"size mismatch|shape|mat1 and mat2", m, re.I):
            return ("The text encoder, VAE or a LoRA doesn't match this model. Krea 2 uses qwen3vl_4b "
                    "(type krea2) and qwen_image_vae; Flux uses clip_l + t5xxl (type flux) and ae.")
    return ""


def describe_node_errors(data: dict) -> str:
    """ComfyUI's /prompt rejection -> readable lines."""
    out = []
    err = (data or {}).get("error") or {}
    for nid, ne in ((data or {}).get("node_errors") or {}).items():
        for e in ne.get("errors") or []:
            det = e.get("details") or ""
            out.append(f"• {nice_node(nid)}: {e.get('message', '')}" + (f" - {det}" if det else ""))
    if not out and isinstance(err, dict) and err.get("message"):
        out.append(err["message"] + (f" - {err.get('details')}" if err.get("details") else ""))
    return "\n".join(out) or "ComfyUI refused the job."
