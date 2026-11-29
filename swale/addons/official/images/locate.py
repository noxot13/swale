"""Find ComfyUI installs that are already on this computer, and the Python each one runs with.

Looked for (cheap folder checks only, nothing is started):
  Linux   ~/ComfyUI and a few usual spots, Stability Matrix (~/.local/share/StabilityMatrix/Packages/*,
          its library.json, portable Data/Packages folders)
  Windows C:\\ComfyUI, the portable build (ComfyUI_windows_portable), the ComfyUI Desktop app,
          Stability Matrix (%APPDATA%, library.json, portable Data\\Packages folders on any drive)
"""
from __future__ import annotations

import json
import os
import string
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

IS_WIN = sys.platform == "win32"


@dataclass
class ComfyInstall:
    root: str                          # the folder with main.py
    python: str = ""                   # the Python that runs it ("" = not found - ask)
    label: str = ""                    # e.g. "Stability Matrix · ComfyUI"
    kind: str = "folder"               # folder | stability-matrix | desktop | portable | private
    args: list = field(default_factory=list)   # extra launch arguments (ComfyUI Desktop: --base-directory …)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ComfyInstall":
        return cls(str(d.get("root") or ""), str(d.get("python") or ""), str(d.get("label") or ""),
                   str(d.get("kind") or "folder"), [str(a) for a in (d.get("args") or [])])


def is_comfy_root(p: Path) -> bool:
    try:
        return (p / "main.py").is_file() and (p / "comfy").is_dir() and (p / "nodes.py").is_file()
    except OSError:
        return False


def _py_in(venv: Path) -> Path | None:
    for rel in (("Scripts", "python.exe"),) if IS_WIN else (("bin", "python3"), ("bin", "python")):
        p = venv.joinpath(*rel)
        if p.exists():
            return p
    return None


def find_python(root: Path) -> str:
    """The Python a ComfyUI folder normally runs with: its venv / .venv, a venv next to it, or the
    portable build's python_embeded."""
    cands = [root / "venv", root / ".venv", root.parent / "venv", root.parent / ".venv"]
    for v in cands:
        p = _py_in(v)
        if p:
            return str(p)
    for d in (root.parent / "python_embeded", root / "python_embeded", root.parent / "python_embedded"):
        exe = d / ("python.exe" if IS_WIN else "python3")
        if exe.exists():
            return str(exe)
    return ""


def _home() -> Path:
    return Path.home()


def _sm_package_dirs() -> list[Path]:
    """Stability Matrix 'Packages' folders (installed ones and portable copies)."""
    out: list[Path] = []
    if IS_WIN:
        appdata = Path(os.environ.get("APPDATA") or _home() / "AppData" / "Roaming")
        libs = [appdata / "StabilityMatrix"]
        cfgs = [appdata / "StabilityMatrix" / "library.json"]
    else:
        xdg_data = Path(os.environ.get("XDG_DATA_HOME") or _home() / ".local" / "share")
        xdg_cfg = Path(os.environ.get("XDG_CONFIG_HOME") or _home() / ".config")
        libs = [xdg_data / "StabilityMatrix", xdg_cfg / "StabilityMatrix"]
        cfgs = [xdg_cfg / "StabilityMatrix" / "library.json", xdg_data / "StabilityMatrix" / "library.json"]
    for c in cfgs:
        try:
            lp = json.loads(c.read_text(encoding="utf-8")).get("LibraryPath")
            if lp:
                libs.insert(0, Path(lp))
        except (OSError, ValueError, AttributeError):
            pass
    for lib in libs:
        out.append(lib / "Packages")
        out.append(lib / "Data" / "Packages")
    # portable Stability Matrix: <somewhere>/StabilityMatrix*/Data/Packages
    roots: list[Path] = [_home(), _home() / "Applications", _home() / "AI", _home() / "Desktop", _home() / "Downloads"]
    if IS_WIN:
        for letter in string.ascii_uppercase[2:]:
            d = Path(f"{letter}:\\")
            try:
                if d.exists():
                    roots += [d, d / "AI", d / "Apps", d / "Programs"]
            except OSError:
                pass
    for r in roots:
        try:
            for sm in r.iterdir():
                if sm.is_dir() and sm.name.lower().startswith("stabilitymatrix"):
                    out.append(sm / "Data" / "Packages")
        except OSError:
            continue
    return out


def _desktop_installs() -> list[ComfyInstall]:
    """The ComfyUI Desktop app (Windows): code inside the app, models + venv in its 'basePath'."""
    if not IS_WIN:
        return []
    appdata = Path(os.environ.get("APPDATA") or _home() / "AppData" / "Roaming")
    local = Path(os.environ.get("LOCALAPPDATA") or _home() / "AppData" / "Local")
    try:
        cfg = json.loads((appdata / "ComfyUI" / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    base = Path(cfg.get("basePath") or _home() / "Documents" / "ComfyUI")
    out = []
    for prog in ("ComfyUI", "@comfyorgcomfyui-electron", "comfyui-electron"):
        code = local / "Programs" / prog / "resources" / "ComfyUI"
        if is_comfy_root(code):
            py = _py_in(base / ".venv")
            args = ["--base-directory", str(base)]
            extra = appdata / "ComfyUI" / "extra_models_config.yaml"
            if extra.exists():
                args += ["--extra-model-paths-config", str(extra)]
            out.append(ComfyInstall(str(code), str(py or ""), "ComfyUI Desktop app", "desktop", args))
            break
    return out


def candidates() -> list[ComfyInstall]:
    """Every ComfyUI found on this computer, most likely first (no duplicates)."""
    found: list[ComfyInstall] = []
    seen: set[str] = set()

    def add(root: Path, label: str, kind: str):
        try:
            key = str(root.resolve())
        except OSError:
            key = str(root)
        if key in seen or not is_comfy_root(root):
            return
        seen.add(key)
        found.append(ComfyInstall(str(root), find_python(root), label, kind))

    h = _home()
    if IS_WIN:
        plain = [Path("C:/ComfyUI"), h / "ComfyUI", Path("D:/ComfyUI"), h / "Documents" / "ComfyUI"]
        portable = [Path(f"{d}/ComfyUI_windows_portable/ComfyUI") for d in ("C:", "D:", "E:")] + \
                   [h / sub / "ComfyUI_windows_portable" / "ComfyUI" for sub in ("", "Desktop", "Downloads")]
    else:
        plain = [h / "ComfyUI", h / "comfyui", h / "AI" / "ComfyUI", h / "Applications" / "ComfyUI",
                 h / "src" / "ComfyUI", h / "git" / "ComfyUI", h / "Projects" / "ComfyUI", Path("/opt/ComfyUI")]
        portable = []
    for p in plain:
        add(p, _pretty(p), "folder")
    for p in portable:
        add(p, "ComfyUI portable · " + _pretty(p.parent), "portable")
    for pk in _sm_package_dirs():
        try:
            subs = sorted(pk.iterdir()) if pk.is_dir() else []
        except OSError:
            subs = []
        for d in subs:
            add(d, f"Stability Matrix · {d.name}", "stability-matrix")
    for inst in _desktop_installs():
        if inst.root not in seen:
            seen.add(inst.root)
            found.append(inst)
    return found


def install_from_folder(folder: str) -> ComfyInstall | None:
    """A ComfyUI folder the user picked by hand (the folder with main.py, or its parent)."""
    p = Path(folder).expanduser()
    for root in (p, p / "ComfyUI"):
        if is_comfy_root(root):
            kind = "stability-matrix" if "packages" in [x.lower() for x in root.parts] else \
                "portable" if (root.parent / "python_embeded").exists() else "folder"
            return ComfyInstall(str(root), find_python(root), _pretty(root), kind)
    return None


def _pretty(p: Path) -> str:
    try:
        return "~/" + str(p.relative_to(_home())).replace("\\", "/") if not IS_WIN else str(p)
    except ValueError:
        return str(p)
