"""Which graphics card is in this computer, and which PyTorch build fits it (private ComfyUI)."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from swale.platform.base import popen_flags

TORCH_INDEX = "https://download.pytorch.org/whl/"


@dataclass
class GpuInfo:
    vendor: str = "none"        # nvidia | amd | intel | none
    name: str = ""
    cuda: tuple = ()            # highest CUDA version the NVIDIA driver supports, e.g. (13, 0)

    @property
    def label(self) -> str:
        return self.name or {"nvidia": "NVIDIA graphics", "amd": "AMD graphics", "intel": "Intel graphics"}.get(
            self.vendor, "no supported graphics card found")


@dataclass
class TorchChoice:
    flavor: str                 # cu130 | cu126 | rocm7.2 | xpu | cpu
    label: str                  # "PyTorch for NVIDIA (CUDA 13.0)"
    note: str = ""              # shown under the choice (e.g. AMD on Windows)
    approx_gb: float = 3.0

    @property
    def index_url(self) -> str:
        return TORCH_INDEX + self.flavor


def _run(cmd: list[str], timeout: float = 8.0) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **popen_flags())
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def detect() -> GpuInfo:
    smi = shutil.which("nvidia-smi")
    if smi:
        out = _run([smi])
        names = _run([smi, "--query-gpu=name", "--format=csv,noheader"]).strip().splitlines()
        m = re.search(r"CUDA Version:\s*(\d+)\.(\d+)", out)
        if names or m:
            return GpuInfo("nvidia", names[0].strip() if names else "NVIDIA graphics",
                           (int(m.group(1)), int(m.group(2))) if m else ())
    if sys.platform == "win32":
        out = _run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"], 15)
        names = [n.strip() for n in out.splitlines() if n.strip()]
        for vendor, pat in (("nvidia", r"nvidia|geforce|rtx|quadro"), ("amd", r"amd|radeon"), ("intel", r"intel.*arc")):
            hit = next((n for n in names if re.search(pat, n, re.I)), "")
            if hit:
                return GpuInfo(vendor, hit)
        return GpuInfo("none", names[0] if names else "")
    vendors = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel"}
    seen = []
    for v in sorted(Path("/sys/class/drm").glob("card*/device/vendor")):
        try:
            seen.append(vendors.get(v.read_text().strip(), ""))
        except OSError:
            continue
    for vendor in ("nvidia", "amd", "intel"):
        if vendor in seen:
            name = ""
            lspci = _run(["lspci"]) if shutil.which("lspci") else ""
            for line in lspci.splitlines():
                if re.search(r"VGA|3D|Display", line) and re.search(vendor if vendor != "amd" else r"AMD|ATI",
                                                                       line, re.I):
                    name = line.split(":", 2)[-1].strip()
                    break
            if vendor == "intel" and not re.search(r"\bArc\b", name):
                continue                           # built-in Intel graphics: CPU is about as fast
            return GpuInfo(vendor, name)
    return GpuInfo()


def choose_torch(g: GpuInfo, platform: str | None = None) -> TorchChoice:
    platform = platform or sys.platform
    if g.vendor == "nvidia":
        if not g.cuda or g.cuda >= (13, 0):
            return TorchChoice("cu130", "PyTorch for NVIDIA (CUDA 13.0)", approx_gb=4.5)
        return TorchChoice("cu126", "PyTorch for NVIDIA (CUDA 12.6)",
                           "Your NVIDIA driver is older; updating it lets PyTorch use CUDA 13.", approx_gb=4.5)
    if g.vendor == "amd":
        if platform.startswith("linux"):
            return TorchChoice("rocm7.2", "PyTorch for AMD (ROCm 7.2)",
                               "ROCm supports most Radeon RX 6000 / 7000 / 9000 cards.", approx_gb=6.0)
        return TorchChoice("cpu", "PyTorch for the processor (CPU)",
                           "PyTorch has no official AMD build for Windows yet, so images would be made on the "
                           "processor (very slow). For your Radeon card, install ComfyUI with AMD support "
                           "(ComfyUI Desktop or Stability Matrix) and point Swale at it instead.", 1.0)
    if g.vendor == "intel":
        return TorchChoice("xpu", "PyTorch for Intel Arc (XPU)", approx_gb=3.0)
    return TorchChoice("cpu", "PyTorch for the processor (CPU)",
                       "No supported graphics card was found, so images are made on the processor - "
                       "expect minutes per picture.", 1.0)


def wheel_version(choice: TorchChoice, pkg: str, opener=urllib.request.urlopen) -> str:
    """Newest version of torch / torchvision / torchaudio on that PyTorch index for this Python
    and OS (pinned, so pip can't swap in a different build from PyPI)."""
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    plat = "win_amd64" if sys.platform == "win32" else "manylinux"
    with opener(f"{choice.index_url}/{pkg}/", timeout=30) as r:
        html = r.read().decode("utf-8", "replace")
    vers = set()
    for m in re.finditer(rf"{pkg}-([0-9][0-9.]*)(?:%2B|\+)([a-z0-9.]+)-{tag}-{tag}-([a-z0-9_]+)\.whl", html):
        if m.group(2) == choice.flavor and plat in m.group(3):
            vers.add(m.group(1))
    if not vers:
        raise RuntimeError(f"PyTorch has no {pkg} build for Python {sys.version_info.major}."
                           f"{sys.version_info.minor} with {choice.label} yet.")
    best = max(vers, key=lambda v: tuple(int(x) for x in v.split(".") if x.isdigit()))
    return f"{best}+{choice.flavor}"
