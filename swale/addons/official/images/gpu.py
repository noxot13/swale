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
    vram: int = 0               # bytes of graphics memory (0 = unknown)
    gfx: str = ""               # AMD: gfx target, e.g. gfx1103 (Linux: from the driver; Windows: by name)
    igpu: bool = False          # built into the processor (shares system memory)

    @property
    def label(self) -> str:
        return self.name or {"nvidia": "NVIDIA graphics", "amd": "AMD graphics", "intel": "Intel graphics"}.get(
            self.vendor, "no supported graphics card found")


@dataclass
class TorchChoice:
    flavor: str                 # cu130 | cu126 | rocm7.2 | rocm-win | xpu | cpu
    label: str                  # "PyTorch for NVIDIA (CUDA 13.0)"
    note: str = ""              # shown under the choice (e.g. AMD on Windows)
    approx_gb: float = 3.0
    index: str = ""             # a different package index (AMD's own for Windows)
    gfx: str = ""               # AMD Windows: torch[device-<gfx>]
    env: dict | None = None     # extra environment for ComfyUI (Linux iGPU: HSA_OVERRIDE_GFX_VERSION)

    @property
    def index_url(self) -> str:
        return self.index or TORCH_INDEX + self.flavor


def _run(cmd: list[str], timeout: float = 8.0) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **popen_flags())
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _remote_gpu() -> dict:
    try:
        from swale.core import remote
        return remote.get("gpu", {}) or {}
    except Exception:  # noqa: BLE001
        return {}


IGPU_PAT = re.compile(r"\b(\d{3}M|8060S|8050S|8040S|Vega \d+|Radeon\(TM\) Graphics|Radeon Graphics)\b", re.I)


def gfx_from_version(v: int) -> str:
    """KFD gfx_target_version (e.g. 110003, 90012) -> 'gfx1103' / 'gfx90c'."""
    major, minor, step = v // 10000, (v // 100) % 100, v % 100
    return f"gfx{major}{minor}{step:x}"


def linux_amd_gfx(root: Path = Path("/sys/class/kfd/kfd/topology/nodes")) -> list[tuple[str, int]]:
    """[(gfx, local memory bytes)] for each AMD GPU the ROCm driver sees (Linux)."""
    out = []
    for props in sorted(root.glob("*/properties")):
        try:
            text = props.read_text()
        except OSError:
            continue
        m = re.search(r"gfx_target_version\s+(\d+)", text)
        if not m or int(m.group(1)) == 0:
            continue                                  # a CPU node
        mem = 0
        for b in sorted(props.parent.glob("mem_banks/*/properties")):
            try:
                mm = re.search(r"size_in_bytes\s+(\d+)", b.read_text())
                mem = max(mem, int(mm.group(1)) if mm else 0)
            except OSError:
                pass
        out.append((gfx_from_version(int(m.group(1))), mem))
    return out


def linux_vram(vendor: str) -> int:
    best = 0
    for f in Path("/sys/class/drm").glob("card*/device/mem_info_vram_total"):
        try:
            best = max(best, int(f.read_text().strip()))
        except (OSError, ValueError):
            pass
    return best


def windows_vram() -> int:
    """Graphics memory from the registry (Win32_VideoController.AdapterRAM stops at 4 GB)."""
    out = _run(["powershell", "-NoProfile", "-Command",
                "Get-ItemProperty 'HKLM:\\SYSTEM\\ControlSet001\\Control\\Class\\"
                "{4d36e968-e325-11ce-bfc1-08002be10318}\\0*' -ErrorAction SilentlyContinue | "
                "ForEach-Object { $_.'HardwareInformation.qwMemorySize' }"], 15)
    vals = [int(x) for x in re.findall(r"\d+", out)]
    return max(vals) if vals else 0


def amd_windows_target(name: str, cfg: dict | None = None) -> tuple[str, bool]:
    """(gfx target, preview?) for an AMD card name on Windows, from the (online / built-in) list."""
    cfg = cfg if cfg is not None else _remote_gpu().get("amd_windows", {})
    for key, preview in (("targets", False), ("preview_targets", True)):
        for gfx, pats in (cfg.get(key) or {}).items():
            if any(p.lower() in name.lower() for p in pats):
                return gfx, preview
    return "", False


def vram_tier(g: GpuInfo) -> int:
    """8 (≤ 8 GB, built-in graphics or processor only), 12 (8-12 GB) or 16 (16 GB +)."""
    if g.vendor == "none" or g.igpu or not g.vram:
        return 8 if (g.vendor == "none" or g.igpu) else 12 if g.vendor == "nvidia" else 8
    gb = g.vram / 2 ** 30
    return 16 if gb >= 15 else 12 if gb >= 9.5 else 8


def detect() -> GpuInfo:
    smi = shutil.which("nvidia-smi")
    if smi:
        out = _run([smi])
        names = _run([smi, "--query-gpu=name", "--format=csv,noheader"]).strip().splitlines()
        mem = _run([smi, "--query-gpu=memory.total", "--format=csv,noheader,nounits"]).strip().splitlines()
        m = re.search(r"CUDA Version:\s*(\d+)\.(\d+)", out)
        if names or m:
            vram = int(float(mem[0])) * 2 ** 20 if mem and re.match(r"^\d+(\.\d+)?$", mem[0].strip()) else 0
            return GpuInfo("nvidia", names[0].strip() if names else "NVIDIA graphics",
                           (int(m.group(1)), int(m.group(2))) if m else (), vram)
    if sys.platform == "win32":
        out = _run(["powershell", "-NoProfile", "-Command",
                    "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"], 15)
        names = [n.strip() for n in out.splitlines() if n.strip()]
        for vendor, pat in (("nvidia", r"nvidia|geforce|rtx|quadro"), ("amd", r"amd|radeon"), ("intel", r"intel.*arc")):
            hit = next((n for n in names if re.search(pat, n, re.I)), "")
            if hit:
                g = GpuInfo(vendor, hit, vram=windows_vram())
                if vendor == "amd":
                    g.gfx = amd_windows_target(hit)[0]
                    g.igpu = bool(IGPU_PAT.search(hit)) and not re.search(r"\bRX\b", hit)
                return g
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
            g = GpuInfo(vendor, name, vram=linux_vram(vendor))
            if vendor == "amd":
                gfx = linux_amd_gfx()
                if gfx:
                    g.gfx = max(gfx, key=lambda t: t[1])[0]
                # built-in Radeon: little dedicated memory (the BIOS carve-out) or a known APU name
                g.igpu = bool(IGPU_PAT.search(name)) or (0 < g.vram <= 2 * 2 ** 30) or \
                    g.gfx in ("gfx1103", "gfx1035", "gfx1036", "gfx90c", "gfx1150", "gfx1151", "gfx1152")
            return g
    return GpuInfo()


def choose_torch(g: GpuInfo, platform: str | None = None) -> TorchChoice:
    platform = platform or sys.platform
    if g.vendor == "nvidia":
        if not g.cuda or g.cuda >= (13, 0):
            return TorchChoice("cu130", "PyTorch for NVIDIA (CUDA 13.0)", approx_gb=4.5)
        return TorchChoice("cu126", "PyTorch for NVIDIA (CUDA 12.6)",
                           "Your NVIDIA driver is older; updating it lets PyTorch use CUDA 13.", approx_gb=4.5)
    if g.vendor == "amd":
        rg = _remote_gpu()
        if platform.startswith("linux"):
            lin = rg.get("amd_linux", {})
            flavor = lin.get("flavor") or "rocm7.2"
            override = (lin.get("hsa_override") or {}).get(g.gfx, "")
            if g.igpu:
                return TorchChoice(flavor, f"PyTorch for AMD built-in graphics (ROCm {flavor[4:]})",
                                   f"Built-in Radeon graphics ({g.gfx or 'unknown chip'}) share the computer's memory. "
                                   + (f"ROCm doesn't list this chip, so Swale runs it as {override} "
                                      f"(HSA_OVERRIDE_GFX_VERSION). " if override else "")
                                   + "Swale tests the graphics after installing and uses the processor instead "
                                     "if the test fails. Small models (SD 1.5, Anima) suit built-in graphics best.",
                                   approx_gb=6.0, gfx=g.gfx,
                                   env={"HSA_OVERRIDE_GFX_VERSION": override} if override else None)
            return TorchChoice(flavor, f"PyTorch for AMD (ROCm {flavor[4:]})",
                               "ROCm supports most Radeon RX 6000 / 7000 / 9000 cards."
                               + (f" Your card ({g.gfx}) runs as {override}." if override else ""),
                               approx_gb=6.0, gfx=g.gfx,
                               env={"HSA_OVERRIDE_GFX_VERSION": override} if override else None)
        win = rg.get("amd_windows", {})
        gfx, preview = (g.gfx, False) if g.gfx and g.gfx in (win.get("targets") or {}) else \
            amd_windows_target(g.name, win) if g.name else ("", False)
        if gfx and win.get("index_url"):
            return TorchChoice("rocm-win", f"PyTorch for AMD on Windows ({gfx})",
                               "AMD's own PyTorch build for Windows (ROCm), picked for your card."
                               + (" Your card is in AMD's preview list - if pictures fail, choose "
                                  "Processor (CPU) instead." if preview else ""),
                               approx_gb=4.0, index=win["index_url"], gfx=gfx)
        return TorchChoice("cpu", "PyTorch for the processor (CPU)",
                           "Swale didn't find an AMD PyTorch build for this card on Windows, so images would be "
                           "made on the processor (very slow). If your Radeon is an RX 7000 / 9000, update "
                           "Swale's online list in Settings → Online fixes & tips, or install ComfyUI with AMD "
                           "support (ComfyUI Desktop) and point Swale at it instead.", 1.0)
    if g.vendor == "intel":
        return TorchChoice("xpu", "PyTorch for Intel Arc (XPU)", approx_gb=3.0)
    return TorchChoice("cpu", "PyTorch for the processor (CPU)",
                       "No supported graphics card was found, so images are made on the processor - "
                       "expect minutes per picture.", 1.0)


def _vt(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v))


def amd_windows_pins(choice: TorchChoice, opener=urllib.request.urlopen, cfg: dict | None = None) -> list[str]:
    """pip requirements for AMD's Windows PyTorch: the newest torch that has a matching torchvision
    (torchvision 0.N pairs with torch 2.(N-15)) for this Python. Offline / page trouble: unpinned
    names, and pip picks from AMD's index itself."""
    cfg = cfg if cfg is not None else _remote_gpu().get("amd_windows", {})
    page = (cfg.get("torch_page") or choice.index_url).rstrip("/") + "/"
    off = int(cfg.get("vision_offset", 15))
    tag = f"cp{sys.version_info.major}{sys.version_info.minor}"
    want = [f"torch[device-{choice.gfx}]", "torchvision"]
    try:
        found: dict[str, dict[str, set]] = {}
        for pkg in ("torch", "torchvision"):
            with opener(f"{page}{pkg}/", timeout=30) as r:
                html = r.read().decode("utf-8", "replace")
            for m in re.finditer(rf"{pkg}-([0-9][0-9.]*)(?:%2B|\+)(rocm[0-9.]+)-{tag}-{tag}-win_amd64\.whl", html):
                found.setdefault(pkg, {}).setdefault(m.group(2), set()).add(m.group(1))
        best = None
        for rocm, tv in found.get("torch", {}).items():
            for t in tv:
                parts = _vt(t)
                if len(parts) < 2:
                    continue
                vis = f"0.{parts[1] + off}"
                vv = [v for v in found.get("torchvision", {}).get(rocm, set()) if v.startswith(vis + ".") or v == vis]
                if vv:
                    cand = (_vt(t), _vt(rocm), t, max(vv, key=_vt), rocm)
                    best = cand if best is None or cand[:2] > best[:2] else best
        if best:
            return [f"torch[device-{choice.gfx}]=={best[2]}+{best[4]}", f"torchvision=={best[3]}+{best[4]}"]
    except (OSError, ValueError):
        pass
    return want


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
