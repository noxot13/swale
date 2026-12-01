"""Download Swale's own ComfyUI + the right PyTorch build (only when you choose that option).

Code goes to <data>/swale/addons/images/ComfyUI, Python packages to …/images/pylib (pip --target,
like the TTS add-on), models / outputs to <data>/swale/ai-images. Nothing touches your system
Python, and no model is downloaded.
"""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import threading
import urllib.request
import zipfile
from pathlib import Path

from swale import __version__

from . import config, gpu

COMFY_REPO = "comfyanonymous/ComfyUI"
TORCH_PKGS = ("torch", "torchvision", "torchaudio")


def latest_release(opener=urllib.request.urlopen) -> tuple[str, str]:
    """(tag, zip url) of ComfyUI's newest release."""
    req = urllib.request.Request(f"https://api.github.com/repos/{COMFY_REPO}/releases/latest",
                                 headers={"User-Agent": f"Swale/{__version__}", "Accept": "application/vnd.github+json"})
    with opener(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8"))
    tag = data.get("tag_name") or ""
    if not tag:
        raise RuntimeError("Couldn't find ComfyUI's latest release on GitHub.")
    return tag, f"https://github.com/{COMFY_REPO}/archive/refs/tags/{tag}.zip"


def fetch(url: str, dest: Path, progress, cancel: threading.Event, what: str) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": f"Swale/{__version__}"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        n = 0
        while True:
            if cancel.is_set():
                from swale.addons.official.base import InstallCancelled
                raise InstallCancelled()
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            n += len(chunk)
            progress(n, total, f"Downloading {what}… {n / 1e6:.0f} MB")


def unpack_comfy(zip_path: Path, dest: Path) -> None:
    """Unpack the GitHub source zip (one top folder) into ``dest``, replacing an older copy but
    keeping nothing else (models never live here)."""
    tmp = Path(tempfile.mkdtemp(prefix="swale-comfy-", dir=str(dest.parent)))
    try:
        with zipfile.ZipFile(zip_path) as z:
            for n in z.namelist():
                p = Path(n)
                if p.is_absolute() or ".." in p.parts:
                    raise RuntimeError("The ComfyUI download contains unsafe paths.")
            z.extractall(tmp)
        tops = [d for d in tmp.iterdir() if d.is_dir()]
        if len(tops) != 1 or not (tops[0] / "main.py").is_file():
            raise RuntimeError("The ComfyUI download doesn't look like ComfyUI.")
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(tops[0]), str(dest))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def requirements(root: Path) -> list[str]:
    """ComfyUI's requirements.txt without torch / torchvision / torchaudio (pinned separately)."""
    out = []
    try:
        lines = (root / "requirements.txt").read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.split(r"[<>=!~\[ ;]", line, 1)[0].strip().lower()
        if name in TORCH_PKGS:
            continue
        out.append(line)
    return out


def pip_groups(choice: gpu.TorchChoice, root: Path) -> list[tuple[list[str], list[str]]]:
    """One pip run for everything: pip --target can't see packages from an earlier run, so a
    second run would fetch a different torch as a dependency. torch / torchvision / torchaudio are
    pinned to the build from PyTorch's own index; the rest comes from PyPI."""
    if choice.flavor == "rocm-win":
        # AMD's index carries torch + its own ROCm runtime; numpy etc. come from PyPI.
        # torchaudio is left out: ComfyUI runs without it (only its audio nodes need it).
        return [(gpu.amd_windows_pins(choice) + requirements(root),
                 ["--index-url", choice.index_url, "--extra-index-url", "https://pypi.org/simple", "--prefer-binary"])]
    pins = [f"{p}=={gpu.wheel_version(choice, p)}" for p in TORCH_PKGS]
    return [(pins + requirements(root), ["--index-url", choice.index_url,
                                         "--extra-index-url", "https://pypi.org/simple", "--prefer-binary"])]


def install(addon, choice: gpu.TorchChoice, progress, log, cancel: threading.Event) -> None:
    rt = config.runtime_dir()
    rt.mkdir(parents=True, exist_ok=True)
    root = config.private_root()
    progress(1, "Looking up the newest ComfyUI…")
    tag, url = latest_release()
    log(f"ComfyUI {tag}: {url}")
    with tempfile.TemporaryDirectory(prefix="swale-comfy-dl-", dir=str(rt)) as td:
        z = Path(td) / "comfyui.zip"
        fetch(url, z, lambda n, t, txt: progress(2 + 6 * (n / t if t else 0.5), txt), cancel, f"ComfyUI {tag}")
        progress(8, "Unpacking ComfyUI…")
        unpack_comfy(z, root)
    progress(10, f"Installing {choice.label} - this is the big part (several GB)…")
    groups = pip_groups(choice, root)
    marker = config.private_pylib() / ".swale-python"
    if marker.exists() and marker.read_text().strip() != config.py_tag():
        log("Python was updated - reinstalling ComfyUI's packages.")
        shutil.rmtree(config.private_pylib(), ignore_errors=True)
    old = addon.pip_groups
    old_need = addon.pip_need_bytes
    try:
        addon.pip_groups = groups
        # downloads + unpacked wheels side by side: CUDA / ROCm PyTorch is several GB each way
        addon.pip_need_bytes = {"cpu": 3_000_000_000}.get(choice.flavor.split("-")[0],
                                                           14_000_000_000 if "rocm" in choice.flavor else 9_000_000_000)
        addon._pip_install(log, cancel, lambda f, t: progress(10 + 87 * f, t))
    finally:
        addon.pip_groups = old
        addon.pip_need_bytes = old_need
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(config.py_tag())
    from .locate import ComfyInstall
    config.update(install=ComfyInstall(str(root), "", f"Swale's own ComfyUI {tag}", "private").to_dict(),
                  torch=choice.flavor, comfy_version=tag, mode="private", env=dict(choice.env or {}),
                  gfx=choice.gfx, cpu_fallback=False)
    for sub in ("models/checkpoints", "models/diffusion_models", "models/text_encoders", "models/vae",
                "models/loras", "output", "input", "user", "custom_nodes"):
        (config.private_data() / sub).mkdir(parents=True, exist_ok=True)
    if choice.flavor != "cpu":
        progress(97, "Testing the graphics…")
        ok, why = gpu_test(choice.env)
        if ok:
            log(f"Graphics test passed: {why}")
        else:
            log(f"Graphics test failed: {why}")
            config.update(cpu_fallback=True, gpu_test=why)
            log("Pictures will be made on the processor (slow). Settings in the AI Images tab → Engine "
                "let you try the graphics again after a driver update.")
    progress(98, "ComfyUI installed")


GPU_TEST = ("import torch,sys\n"
            "ok = torch.cuda.is_available() or (hasattr(torch, 'xpu') and torch.xpu.is_available())\n"
            "dev = 'cuda' if torch.cuda.is_available() else 'xpu'\n"
            "assert ok, 'PyTorch sees no graphics card'\n"
            "x = torch.ones((256, 256), device=dev)\n"
            "y = (x @ x).sum().item()\n"
            "assert abs(y - 256 ** 3) < 1, y\n"
            "name = torch.cuda.get_device_name(0) if dev == 'cuda' else 'Intel XPU'\n"
            "print('OK', name)\n")


def gpu_test(extra_env: dict | None = None, timeout: float = 240) -> tuple[bool, str]:
    """Run a tiny calculation on the graphics with the private ComfyUI's PyTorch."""
    import os
    import subprocess
    from swale.platform.base import console_python, popen_flags
    env = dict(os.environ, PYTHONPATH=str(config.private_pylib()), PYTHONNOUSERSITE="1")
    for k, v in (extra_env or {}).items():
        if v and k not in os.environ:
            env[k] = str(v)
    try:
        r = subprocess.run([console_python(), "-s", "-c", GPU_TEST], capture_output=True, text=True, env=env,
                           timeout=timeout, **popen_flags())
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    out = (r.stdout + r.stderr).strip()
    if r.returncode == 0 and "OK" in r.stdout:
        return True, r.stdout.strip().splitlines()[-1][3:]
    return False, (out.splitlines() or ["no output"])[-1][:300]


def python_ok() -> str:
    """'' or why this Swale's Python can't run a private ComfyUI."""
    if getattr(sys, "frozen", False):
        return "This Swale build can't install Python packages."
    if sys.version_info < (3, 10):
        return "ComfyUI needs Python 3.10 or newer."
    return ""
