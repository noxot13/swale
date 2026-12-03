"""Model files: where they are, what kind they are, and what's missing.

Swale never downloads a model by itself. When a model type needs a file you don't have, the tab
says which file, what it's for, where it goes and links to it; "Download it for me" only runs
when you press it.
"""
from __future__ import annotations

import json
import re
import struct
import threading
import urllib.error
import urllib.request
from pathlib import Path

from . import workflows as wf

FOLDER_ALIASES = {"text_encoders": ("text_encoders", "clip"), "diffusion_models": ("diffusion_models", "unet"),
                  "checkpoints": ("checkpoints",), "vae": ("vae",), "loras": ("loras",),
                  "upscale_models": ("upscale_models",)}


def resolve(name: str, folder: str, folder_paths: dict) -> Path | None:
    """Full path of a file ComfyUI lists (``name`` may contain sub-folders), or None."""
    name = wf.strip_prefix(name or "")
    if not name:
        return None
    for key in FOLDER_ALIASES.get(folder, (folder,)):
        for d in folder_paths.get(key, []) or []:
            p = Path(d) / name
            try:
                if p.is_file():
                    return p
            except OSError:
                continue
    return None


def first_dir(folder: str, folder_paths: dict) -> Path | None:
    """Where to put a new file of this kind: the folder named like ComfyUI's current name (e.g.
    models/diffusion_models rather than the old models/unet), outside ComfyUI's output folder."""
    dirs = [Path(d) for key in FOLDER_ALIASES.get(folder, (folder,)) for d in (folder_paths.get(key) or [])]
    dirs = [d for d in dirs if "output" not in [p.lower() for p in d.parts[-2:-1]]] or dirs
    for d in dirs:
        if d.name == folder:
            return d
    return dirs[0] if dirs else None


def safetensors_keys(path: Path, limit: int = 100_000_000) -> tuple[list[str], dict]:
    """Tensor names + metadata from a .safetensors header (reads only the header)."""
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        if n <= 0 or n > limit:
            raise ValueError("not a safetensors file")
        head = json.loads(f.read(n).decode("utf-8"))
    meta = head.pop("__metadata__", {}) or {}
    return list(head.keys()), meta


def classify(path: Path) -> dict:
    """Guess what a model file is from its tensor names.

    kind: checkpoint | diffusion | anima | lora | vae | text_encoder | unknown
    base: sdxl | sd15 | sd2 | flux | krea | "" ; has_clip / has_vae for checkpoints."""
    out = {"kind": "unknown", "base": "", "has_clip": False, "has_vae": False}
    if path.suffix.lower() not in (".safetensors", ".sft"):
        return out
    try:
        keys, meta = safetensors_keys(path)
    except (OSError, ValueError, struct.error, UnicodeDecodeError):
        return out
    ks = set(keys)

    def anyp(*prefixes):
        return any(k.startswith(prefixes) for k in ks)
    if any(".lora_" in k or "lora_down" in k or "lora_A" in k for k in keys[:400]):
        out["kind"] = "lora"
        return out
    has_unet = anyp("model.diffusion_model.")
    out["has_clip"] = anyp("conditioner.embedders.", "cond_stage_model.", "text_encoders.", "clip_l.",
                           "te.", "text_model.")
    out["has_vae"] = anyp("first_stage_model.", "vae.")
    if anyp("conditioner.embedders.1"):
        out["base"] = "sdxl"
    elif anyp("cond_stage_model.model."):
        out["base"] = "sd2"
    elif anyp("cond_stage_model.transformer."):
        out["base"] = "sd15"
    cosmos = anyp("net.blocks.", "net.llm_adapter", "llm_adapter.", "model.diffusion_model.llm_adapter") or \
        any("llm_adapter" in k for k in keys[:2000])
    if cosmos or re.search(r"anima", path.name, re.I):
        out["kind"] = "anima"
        return out
    if has_unet and (out["has_clip"] or out["has_vae"]):
        out["kind"] = "checkpoint"
        return out
    if has_unet or anyp("double_blocks.", "single_blocks.", "transformer_blocks.", "joint_blocks.", "blocks.0."):
        out["kind"] = "diffusion"
        if anyp("double_blocks.", "model.diffusion_model.double_blocks."):
            out["base"] = "flux"
        return out
    if anyp("encoder.down.", "decoder.up.", "encoder.conv_in", "decoder.conv_in"):
        out["kind"] = "vae"
        return out
    if anyp("text_model.", "encoder.block.", "model.layers.", "shared.weight", "embed_tokens"):
        out["kind"] = "text_encoder"
        return out
    return out


def type_warning(t: str, name: str, info: dict, folder_paths: dict) -> tuple[str, str]:
    """(message, suggested type) when the picked file doesn't fit the model type, else ("", "")."""
    if not name:
        return "", ""
    if t == "checkpoint":
        if re.search(r"anima", name, re.I):
            return ("This looks like an Anima model. Anima files don't contain a text encoder, so "
                    "Checkpoint can't run them.", "anima")
        p = resolve(name, "checkpoints", folder_paths)
        if p:
            c = classify(p)
            if c["kind"] == "anima":
                return "This file is an Anima model, not an all-in-one checkpoint.", "anima"
            if c["kind"] == "diffusion" or (c["kind"] == "checkpoint" and not c["has_clip"]):
                return ("This file has no text encoder (CLIP) inside - it's a model-only file. Use "
                        "Diffusion model and pick its text encoder and VAE.", "diffusion")
    elif t == "diffusion":
        p = resolve(name, "diffusion_models", folder_paths)
        if p:
            c = classify(p)
            if c["kind"] == "anima":
                return "This is an Anima model - Anima has its own model type.", "anima"
            if c["kind"] == "checkpoint" and c["has_clip"]:
                return ("This file is an all-in-one checkpoint (it has its own text encoder and VAE). "
                        "Move it to models/checkpoints and use Checkpoint.", "checkpoint")
        if re.search(r"anima", name, re.I):
            return "This looks like an Anima model - Anima has its own model type.", "anima"
    elif t == "anima":
        p = resolve(name, "checkpoints" if name.startswith(wf.CKPT_PREFIX) else "diffusion_models", folder_paths)
        if p:
            c = classify(p)
            if c["kind"] == "checkpoint" and c["has_clip"] and c["base"] in ("sdxl", "sd15", "sd2"):
                return ("This is a normal SDXL / SD checkpoint, not Anima.", "checkpoint")
    return "", ""


def missing_files(s: dict, info: dict) -> list[dict]:
    """Files the current settings need that ComfyUI doesn't list. Each: {name, folder, what, url,
    size, field}."""
    t = s["type"]
    p = s["per_type"][t]
    need: list[tuple[str, str, str]] = []           # (field, name, folder)
    if t == "checkpoint":
        need.append(("model", p.get("model", ""), "checkpoints"))
        if p.get("vae"):
            need.append(("vae", p["vae"], "vae"))
    elif t == "diffusion":
        need += [("model", p.get("model", ""), "diffusion_models"), ("clip", p.get("clip", ""), "text_encoders"),
                 ("vae", p.get("vae", ""), "vae")]
        if p.get("clip2"):
            need.append(("clip2", p["clip2"], "text_encoders"))
    else:
        model = p.get("model", "")
        need += [("model", model, "checkpoints" if model.startswith(wf.CKPT_PREFIX) else "diffusion_models"),
                 ("clip", p.get("clip", ""), "text_encoders"), ("vae", p.get("vae", ""), "vae")]
    for l in p.get("loras") or []:
        if l.get("on") and l.get("name"):
            need.append(("lora", l["name"], "loras"))
    if s.get("hires_on") and s.get("hires_upscaler"):
        need.append(("upscaler", s["hires_upscaler"], "upscale_models"))
    out = []
    for field, name, folder in need:
        if folder == "checkpoints" and t == "anima":
            listed = wf.file_list(info, "checkpoints")
            name = wf.strip_prefix(name)
        else:
            listed = wf.file_list(info, folder)
        if name and name in listed:
            continue
        known = wf.KNOWN_FILES.get(Path(name).name, {}) if name else {}
        out.append({"field": field, "name": name, "folder": folder, "what": known.get("what", ""),
                    "url": known.get("url", ""), "size": known.get("size", "")})
    return out


def pick_default(options: list[str], wanted: str, pattern: str = "") -> str:
    """The stored file if it's still there, else the file the type expects, else a name match."""
    if wanted in options:
        return wanted
    base = Path(wanted).name if wanted else ""
    for o in options:
        if base and Path(o).name == base:
            return o
    if pattern:
        for o in options:
            if re.search(pattern, o, re.I):
                return o
    return ""


def range_total(err) -> int | None:
    """The full size a server reports with "416 Range Not Satisfiable" (Content-Range: bytes */N)."""
    try:
        cr = (err.headers or {}).get("Content-Range") or ""
        tail = cr.rsplit("/", 1)[1].strip()
        return int(tail) if tail.isdigit() else None
    except (AttributeError, IndexError, ValueError):
        return None


class Download:
    """Download one model file into a ComfyUI folder - only when the user asked for it."""

    def __init__(self, url: str, dest: Path):
        self.url, self.dest = url, dest
        self.cancel = threading.Event()
        self.done = 0
        self.total = 0

    def run(self, progress=None, _retry: bool = True) -> Path:
        self.dest.parent.mkdir(parents=True, exist_ok=True)
        part = self.dest.with_name(self.dest.name + ".part")
        have = part.stat().st_size if part.exists() else 0
        headers = {"User-Agent": "Swale-AI-Images"}
        if have:
            headers["Range"] = f"bytes={have}-"
        req = urllib.request.Request(self.url, headers=headers)
        try:
            r = urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as e:
            # 416: the .part already holds the whole file (or more) - used to fail on every try
            if e.code != 416 or not have:
                raise
            full = range_total(e)
            if full == have:
                part.replace(self.dest)
                self.done = self.total = have
                return self.dest
            part.unlink(missing_ok=True)
            if not _retry:
                raise
            return self.run(progress, _retry=False)
        with r:
            if have and r.status != 206:
                have = 0
            self.total = int(r.headers.get("Content-Length") or 0) + have
            with open(part, "ab" if have else "wb") as f:
                self.done = have
                while True:
                    if self.cancel.is_set():
                        raise InterruptedError("Download cancelled - press it again to resume.")
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    self.done += len(chunk)
                    if progress:
                        progress(self.done, self.total)
        if self.total and part.stat().st_size != self.total:
            raise RuntimeError("The download looks incomplete - try again (it resumes).")
        part.replace(self.dest)
        return self.dest


def fill_picks(st: dict, info: dict, only_empty: bool = False) -> bool:
    """Fill empty / missing file picks of every type with the file that type expects, if ComfyUI has
    it (the first non-Anima checkpoint, qwen text encoders / VAE, ...). Changes ``st`` in place; True
    if anything changed. Never replaces a pick that ComfyUI lists; ``only_empty`` = only fill blank
    picks of the current type (used at Generate time, so a chosen-but-missing file is still reported)."""
    if not info:
        return False
    changed = False
    for t in wf.TYPES:
        p = st["per_type"][t]
        d = wf.DEFAULTS[t]
        if only_empty and t != st.get("type"):
            continue
        if t == "checkpoint":
            lst = wf.file_list(info, "checkpoints")
            if p["model"] not in lst and lst and not (only_empty and p["model"]):
                good = [x for x in lst if not re.search(r"anima", x, re.I)]
                p["model"] = (good or lst)[0]
                changed = True
            continue
        for field, folder, pat in (("clip", "text_encoders", r"qwen3vl.?4b" if t == "diffusion" else r"qwen.?3.?0?\.?6b"),
                                   ("vae", "vae", r"qwen.?image.?vae")):
            lst = wf.file_list(info, folder)
            if p.get(field) not in lst and not (only_empty and p.get(field)):
                pick = pick_default(lst, d[field], pat)
                if pick and pick != p.get(field):
                    p[field] = pick
                    changed = True
        lst = wf.anima_models(info) if t == "anima" else wf.file_list(info, "diffusion_models")
        if p["model"] not in lst and lst and not (only_empty and p["model"]):
            if t == "anima":
                pick = next((x for x in lst if re.search(r"anima", x, re.I)), "")
            else:
                pick = next((x for x in lst if not re.search(r"anima", x, re.I)), "")
            if pick:
                p["model"] = pick
                changed = True
    return changed
