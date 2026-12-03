"""Get models: turn a Civitai / civitai.red / Hugging Face link into files in the right ComfyUI
folder, with the text encoders / VAE a model needs; starter models by graphics memory.

Plain functions (no Qt) so the tests can check the link parsing and folder choices offline.
Your Civitai API key and Hugging Face token are kept only on this computer
(<data>/swale/addons/images/keys.json, readable only by you) and are only ever sent to their own
site - never along a redirect to another host.
"""
from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import config
from . import workflows as wf

UA = "Swale-AI-Images"
MODEL_EXT = (".safetensors", ".sft", ".gguf", ".ckpt", ".pt", ".pth", ".bin")
CIVITAI_HOSTS = ("civitai.com", "www.civitai.com", "civitai.red", "www.civitai.red", "civitai.green")
HF_HOSTS = ("huggingface.co", "www.huggingface.co", "hf.co")


# ---- keys ----------------------------------------------------------------------------------------
def keys_path() -> Path:
    return config.runtime_dir() / "keys.json"


def load_keys() -> dict:
    try:
        d = json.loads(keys_path().read_text(encoding="utf-8"))
        return {k: str(v) for k, v in d.items() if k in ("civitai", "hf") and v} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_keys(civitai: str = "", hf: str = "") -> None:
    p = keys_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {k: v.strip() for k, v in (("civitai", civitai), ("hf", hf)) if v and v.strip()}
    if not data:
        p.unlink(missing_ok=True)
        return
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def auth_headers(url: str, keys: dict | None = None) -> dict:
    """The key for this URL's own site only."""
    keys = load_keys() if keys is None else keys
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host in CIVITAI_HOSTS and keys.get("civitai"):
        return {"Authorization": f"Bearer {keys['civitai']}"}
    if host in HF_HOSTS and keys.get("hf"):
        return {"Authorization": f"Bearer {keys['hf']}"}
    return {}


class _SameHostAuth(urllib.request.HTTPRedirectHandler):
    """Drop the Authorization header when a redirect leaves the original host (CDN links)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            for k in list(new.headers):
                if k.lower() == "authorization":
                    del new.headers[k]
            new.unredirected_hdrs.pop("Authorization", None)
        return new


_opener = urllib.request.build_opener(_SameHostAuth)


def open_url(url: str, headers: dict | None = None, timeout: float = 60):
    h = {"User-Agent": UA, **auth_headers(url), **(headers or {})}
    return _opener.open(urllib.request.Request(url, headers=h), timeout=timeout)


def get_json(url: str, timeout: float = 30) -> dict | list:
    with open_url(url, {"Accept": "application/json"}, timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---- links ---------------------------------------------------------------------------------------
def parse_link(url: str) -> dict:
    """What a pasted link points at.

    {"site": "civitai", "host", "model_id", "version_id"} | {"site": "hf", "repo", "rev", "path"} |
    {"site": "direct", "url"} | {"site": "", "error"}."""
    url = (url or "").strip()
    if not url:
        return {"site": "", "error": "Paste a link first."}
    if "://" not in url:
        url = "https://" + url
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or "").lower()
    q = urllib.parse.parse_qs(u.query)
    parts = [p for p in u.path.split("/") if p]
    if host in CIVITAI_HOSTS:
        site_host = host.replace("www.", "")
        if len(parts) >= 2 and parts[0] == "models" and parts[1].isdigit():
            vid = (q.get("modelVersionId") or [""])[0]
            return {"site": "civitai", "host": site_host, "model_id": parts[1], "version_id": vid if vid.isdigit() else ""}
        if len(parts) >= 4 and parts[:3] == ["api", "download", "models"] and parts[3].isdigit():
            return {"site": "civitai", "host": site_host, "model_id": "", "version_id": parts[3]}
        if len(parts) >= 3 and parts[:2] == ["api", "v1"] and parts[2] in ("models", "model-versions") and \
                len(parts) > 3 and parts[3].isdigit():
            return {"site": "civitai", "host": site_host, "model_id": parts[3] if parts[2] == "models" else "",
                    "version_id": parts[3] if parts[2] == "model-versions" else ""}
        return {"site": "", "error": "That Civitai link isn't a model page (it should look like "
                                     "civitai.com/models/12345/…)."}
    if host in HF_HOSTS:
        if len(parts) >= 2 and parts[0] in ("datasets", "spaces"):
            return {"site": "", "error": "That's a Hugging Face dataset / space, not a model."}
        if len(parts) < 2:
            return {"site": "", "error": "That Hugging Face link has no model in it."}
        repo = "/".join(parts[:2])
        if len(parts) >= 5 and parts[2] in ("blob", "resolve"):
            return {"site": "hf", "repo": repo, "rev": parts[3], "path": "/".join(parts[4:])}
        if len(parts) >= 4 and parts[2] == "tree":
            return {"site": "hf", "repo": repo, "rev": parts[3], "path": "", "dir": "/".join(parts[4:])}
        return {"site": "hf", "repo": repo, "rev": "main", "path": ""}
    if u.scheme in ("http", "https") and u.path.lower().endswith(MODEL_EXT):
        return {"site": "direct", "url": url}
    return {"site": "", "error": "Paste a Civitai, civitai.red or Hugging Face link (or a direct link to a "
                                 ".safetensors / .gguf file)."}


# ---- folders -------------------------------------------------------------------------------------
CIVITAI_TYPE_FOLDER = {"checkpoint": "checkpoints", "lora": "loras", "locon": "loras", "dora": "loras",
                       "lycoris": "loras", "vae": "vae", "upscaler": "upscale_models",
                       "textualinversion": "embeddings", "controlnet": "controlnet"}
MODEL_ONLY_BASES = r"flux|krea|qwen|wan|hidream|chroma|hunyuan|lumina|cosmos|anima|ltx"


def folder_for(name: str, kind: str = "", base: str = "", path: str = "") -> str:
    """The ComfyUI models/ sub-folder a file belongs in, from what the site says + its name."""
    low = name.lower()
    kind = (kind or "").lower().replace(" ", "")
    for seg in reversed([s.lower() for s in path.split("/")[:-1]]):
        for key, folder in (("text_encoders", "text_encoders"), ("text_encoder", "text_encoders"),
                            ("clip", "text_encoders"), ("vae", "vae"), ("loras", "loras"), ("lora", "loras"),
                            ("diffusion_models", "diffusion_models"), ("unet", "diffusion_models"),
                            ("transformer", "diffusion_models"), ("checkpoints", "checkpoints"),
                            ("upscale_models", "upscale_models")):
            if seg == key:
                return folder
    if kind in CIVITAI_TYPE_FOLDER:
        folder = CIVITAI_TYPE_FOLDER[kind]
        if folder == "checkpoints" and (low.endswith(".gguf") or re.search(MODEL_ONLY_BASES, base or "", re.I)):
            return "diffusion_models"        # Flux / Krea / Anima "checkpoints" are usually model-only
        return folder
    if re.search(r"lora|lycoris|locon", low):
        return "loras"
    if re.search(r"(^|[_\-.])vae([_\-.]|$)|^ae\.safetensors$|qwen_image_vae", low):
        return "vae"
    if re.search(r"clip_[lg]|t5xxl|umt5|qwen3vl|qwen_?3_?0?6b|qwen_?2\.?5_?vl|gemma|llava|text_?encoder", low):
        return "text_encoders"
    if re.search(r"esrgan|upscal|4x[_-]|2x[_-]|swinir|dat_x", low):
        return "upscale_models"
    if low.endswith(".gguf") or re.search(MODEL_ONLY_BASES, low):
        return "diffusion_models"
    return "checkpoints"


def model_dir(folder: str, folder_paths: dict | None = None) -> Path | None:
    """Where new files of this kind go: ComfyUI's own folder list when the engine has told us,
    else the configured ComfyUI's models/<folder>."""
    from . import models
    if folder_paths:
        d = models.first_dir(folder, folder_paths)
        if d:
            return d
    inst = config.install()
    if not inst:
        return None
    base = config.private_data() if inst.kind == "private" else Path(inst.root)
    return base / "models" / folder


def type_for(folder: str, name: str, base: str = "") -> str:
    """Which model type in the tab uses the file (to switch to it after downloading)."""
    if folder == "checkpoints":
        return "anima" if re.search(r"anima", name, re.I) else "checkpoint"
    if folder == "diffusion_models":
        return "anima" if re.search(r"anima", name + base, re.I) else "diffusion"
    return ""


# ---- what a model needs besides itself ------------------------------------------------------------
COMPANIONS = {   # family -> files from KNOWN_FILES / the starter list
    "krea": ["qwen3vl_4b_fp8_scaled.safetensors", "qwen_image_vae.safetensors"],
    "flux": ["clip_l.safetensors", "t5xxl_fp8_e4m3fn.safetensors", "flux-vae-bf16.safetensors"],
    "anima": ["qwen_3_06b_base.safetensors", "qwen_image_vae.safetensors"],
}


def family(name: str, base: str = "") -> str:
    s = f"{name} {base}".lower()
    for fam in ("anima", "krea", "flux"):
        if fam in s:
            return fam
    return ""


def known_file(name: str) -> dict:
    """{name, folder, url, size(bytes), what} for a file Swale knows (built-in + the online list)."""
    base = Path(name).name
    k = wf.KNOWN_FILES.get(base)
    if k:
        return {"name": base, "folder": k["folder"], "url": k["url"], "size": 0, "what": k.get("what", ""),
                "size_text": k.get("size", "")}
    for m in starter_models():
        for f in m.get("files") or []:
            if f.get("name") == base:
                return {"name": base, "folder": f["folder"], "url": f["url"], "size": int(f.get("size") or 0),
                        "what": f"needed by {m.get('name')}", "size_text": human(int(f.get("size") or 0))}
    return {}


def companions_for(name: str, base: str = "", folder: str = "") -> list[dict]:
    if folder not in ("diffusion_models", ""):
        return []
    return [k for k in (known_file(n) for n in COMPANIONS.get(family(name, base), [])) if k]


# ---- looking a link up ---------------------------------------------------------------------------
def human(n: int) -> str:
    if not n:
        return ""
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def lookup(link: dict, fetch=get_json) -> dict:
    """Ask the site what's behind the link. Returns {title, kind, base, page, nsfw, files: [{name, url,
    size, folder, note}]} (best file first)."""
    if link.get("site") == "civitai":
        host = link.get("host") or "civitai.com"
        api = f"https://{host}/api/v1/"
        try:
            if link.get("model_id"):
                m = fetch(api + f"models/{link['model_id']}")
                versions = m.get("modelVersions") or []
                ver = next((v for v in versions if str(v.get("id")) == link.get("version_id")), None) or \
                    (versions[0] if versions else {})
                title, kind, nsfw = m.get("name", ""), m.get("type", ""), bool(m.get("nsfw"))
            else:
                ver = fetch(api + f"model-versions/{link['version_id']}")
                mm = ver.get("model") or {}
                title, kind, nsfw = mm.get("name", ""), mm.get("type", ""), bool(mm.get("nsfw"))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise RuntimeError("Civitai wants you signed in for this model (often mature content). Add your "
                                   "Civitai API key below and try again.") from e
            if e.code == 404 and host != "civitai.com":
                return lookup({**link, "host": "civitai.com"}, fetch)
            raise
        base = ver.get("baseModel", "")
        files = []
        for f in ver.get("files") or []:
            name = f.get("name", "")
            if not name.lower().endswith(MODEL_EXT) or (f.get("type") or "Model") not in ("Model", "Pruned Model", ""):
                if (f.get("type") or "") not in ("VAE",):
                    continue
            meta = f.get("metadata") or {}
            folder = "vae" if f.get("type") == "VAE" else folder_for(name, kind, base)
            note = " · ".join(x for x in (meta.get("fp"), meta.get("size"), meta.get("format")) if x)
            files.append({"name": name, "url": f.get("downloadUrl") or
                          f"https://{host}/api/download/models/{ver.get('id')}",
                          "size": int(float(f.get("sizeKB") or 0) * 1024), "folder": folder, "note": note,
                          "primary": bool(f.get("primary"))})
        files.sort(key=lambda f: (not f["primary"], f["folder"] != folder_for(f["name"], kind, base)))
        mid = link.get("model_id") or (ver.get("modelId") or "")
        return {"title": f"{title} - {ver.get('name', '')}".strip(" -"), "kind": kind, "base": base,
                "page": f"https://{host}/models/{mid}" + (f"?modelVersionId={ver.get('id')}" if ver.get("id") else ""),
                "nsfw": nsfw, "files": files}
    if link.get("site") == "hf":
        repo, rev = link["repo"], link.get("rev") or "main"
        if link.get("path"):
            name = link["path"].split("/")[-1]
            return {"title": f"{repo}: {name}", "kind": "", "base": "", "page": f"https://huggingface.co/{repo}",
                    "nsfw": False, "files": [{"name": name, "folder": folder_for(name, path=link["path"]),
                                              "url": f"https://huggingface.co/{repo}/resolve/{rev}/{link['path']}",
                                              "size": 0, "note": link["path"], "primary": True}]}
        try:
            tree = fetch(f"https://huggingface.co/api/models/{repo}/tree/{rev}?recursive=1")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise RuntimeError("This Hugging Face model is gated or private: accept its terms on the model "
                                   "page, then add your Hugging Face token below.") from e
            raise
        files = []
        for f in tree if isinstance(tree, list) else []:
            p = f.get("path", "")
            if f.get("type") != "file" or not p.lower().endswith(MODEL_EXT) or (link.get("dir") and
                                                                                  not p.startswith(link["dir"])):
                continue
            if p.lower().endswith((".bin", ".pt")) and "/" in p and not re.search(r"lora|vae|upscal", p, re.I):
                continue                    # transformers / diffusers internals, not ComfyUI files
            size = int((f.get("lfs") or {}).get("size") or f.get("size") or 0)
            name = p.split("/")[-1]
            files.append({"name": name, "folder": folder_for(name, path=p), "size": size, "note": p,
                          "url": f"https://huggingface.co/{repo}/resolve/{rev}/{p}", "primary": False})
        files.sort(key=lambda f: (f["folder"] not in ("checkpoints", "diffusion_models"), -f["size"]))
        return {"title": repo, "kind": "", "base": "", "page": f"https://huggingface.co/{repo}", "nsfw": False,
                "files": files}
    if link.get("site") == "direct":
        name = urllib.parse.unquote(urllib.parse.urlsplit(link["url"]).path.split("/")[-1])
        return {"title": name, "kind": "", "base": "", "page": link["url"], "nsfw": False,
                "files": [{"name": name, "folder": folder_for(name), "url": link["url"], "size": 0, "note": "",
                           "primary": True}]}
    raise RuntimeError(link.get("error") or "Unknown link.")


# ---- downloading ---------------------------------------------------------------------------------
def safe_name(name: str) -> str:
    name = Path(str(name).replace("\\", "/")).name
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "model.safetensors"


class Download:
    """One file → <dir>/<name>, resumable (.part), with the site key; cancel with .cancel.set()."""

    def __init__(self, url: str, dest: Path, size: int = 0):
        self.url, self.dest, self.size = url, dest, size
        self.cancel = threading.Event()
        self.done = 0
        self.total = size

    def run(self, progress=None) -> Path:
        if self.dest.exists() and (not self.size or self.dest.stat().st_size == self.size):
            return self.dest                       # already there
        self.dest.parent.mkdir(parents=True, exist_ok=True)
        part = self.dest.with_name(self.dest.name + ".part")
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            r = open_url(self.url, headers)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                host = urllib.parse.urlsplit(self.url).hostname or ""
                site = "Civitai API key" if "civitai" in host else "Hugging Face token" if "hugging" in host else "login"
                raise RuntimeError(f"The site refused the download ({e.code}). It needs your {site} - add it in "
                                   "Get models → Keys.") from e
            if e.code == 416 and have:
                from .models import range_total
                full = range_total(e)
                if full is None or full == have:     # the .part is the whole file
                    part.replace(self.dest)
                    return self.dest
                part.unlink(missing_ok=True)         # it doesn't fit the file: start again
                return self.run(progress)
            raise
        with r:
            if have and r.status != 206:
                have = 0
            self.total = int(r.headers.get("Content-Length") or 0) + have
            ctype = r.headers.get("Content-Type", "")
            if "text/html" in ctype:
                raise RuntimeError("The site sent a web page instead of the file (a login or terms page?). Open "
                                   "the model page, accept / sign in, and add your key in Get models → Keys.")
            with open(part, "ab" if have else "wb") as f:
                self.done = have
                while True:
                    if self.cancel.is_set():
                        raise InterruptedError("Download cancelled - start it again to resume.")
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


def check_space(dest_dir: Path, need: int) -> str:
    import shutil
    try:
        d = dest_dir
        while not d.exists() and d != d.parent:
            d = d.parent
        free = shutil.disk_usage(d).free
    except OSError:
        return ""
    if need and free < need + 500_000_000:
        return f"Not enough free space: {human(need)} needed, {human(free)} free on the drive with {dest_dir}."
    return ""


# ---- starter models ------------------------------------------------------------------------------
def starter_models() -> list[dict]:
    try:
        from swale.core import remote
        return [m for m in (remote.get("starter_models", []) or []) if isinstance(m, dict) and m.get("files")]
    except Exception:  # noqa: BLE001
        return []


TIER_LABELS = {8: "8 GB or less (also built-in graphics / processor)", 12: "8-12 GB", 16: "16 GB or more"}


def starters_for(tier: int) -> list[dict]:
    """The starter models for one tier (exact tier first, then the smaller tiers' picks)."""
    ms = starter_models()
    return [m for m in ms if int(m.get("tier") or 8) == tier] + \
           [m for m in ms if int(m.get("tier") or 8) < tier]


def missing_of(model: dict, folder_paths: dict | None = None) -> list[dict]:
    """The starter model's files that aren't in their folder yet."""
    out = []
    for f in model.get("files") or []:
        d = model_dir(f["folder"], folder_paths)
        if d is None or not (d / f["name"]).exists():
            out.append(f)
    return out


def settings_for(model: dict) -> tuple[str, dict]:
    """(model type, per-type settings) to switch the tab to after a starter model arrived."""
    main = (model.get("files") or [{}])[0]
    t = model.get("type") if model.get("type") in wf.TYPES else type_for(main.get("folder", ""), main.get("name", ""))
    st = dict(model.get("settings") or {})
    st["model"] = main.get("name", "")
    return t or "checkpoint", st


def fix_folder(path: Path, folder_paths: dict | None = None) -> Path:
    """After a download: an all-in-one checkpoint that landed in diffusion_models (or a model-only
    file in checkpoints) is moved to where ComfyUI's loaders look for it."""
    from . import models
    if path.suffix.lower() not in (".safetensors", ".sft"):
        return path
    c = models.classify(path)
    here = path.parent.name
    want = ""
    if here == "checkpoints" and (c["kind"] == "diffusion" or (c["kind"] == "checkpoint" and not c["has_clip"])):
        want = "diffusion_models"
    elif here == "diffusion_models" and c["kind"] == "checkpoint" and c["has_clip"]:
        want = "checkpoints"
    elif c["kind"] == "lora" and here not in ("loras",):
        want = "loras"
    if not want:
        return path
    d = model_dir(want, folder_paths) or path.parent.parent / want
    try:
        d.mkdir(parents=True, exist_ok=True)
        new = d / path.name
        if not new.exists():
            import shutil
            shutil.move(str(path), str(new))
            return new
    except OSError:
        pass
    return path
