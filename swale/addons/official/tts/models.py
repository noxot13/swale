"""Where the Kokoro model files live - and reusing copies that are already on this computer.

The model (~325 MB) and voices (~28 MB) files are large, so before downloading Swale looks in
a few common places for existing copies and, if found, simply points at them. The chosen folder
is saved in Swale's settings (``tts_model_dir``). Swale's own copy lives in
``<data>/swale/models/kokoro`` and is the only copy Swale ever deletes.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from swale.paths import config_dir, models_dir

MODEL_NAME = "kokoro-v1.0.onnx"
VOICES_NAME = "voices-v1.0.bin"
MODEL_BYTES = 325_532_387
VOICES_BYTES = 28_214_398
MODEL_MIN = 100_000_000
VOICES_MIN = 1_000_000
SETTING_KEY = "tts_model_dir"
SIZE_TEXT = "~335 MB"

# Places checked for existing copies (glob patterns under the home folder, search depth).
SEARCH_ROOTS: list[tuple[str, int]] = [
    ("TTS", 4),
    ("TTS/*", 4),
    (".local/share/swale*", 5),
    (".cache/huggingface*", 7),
    ("kokoro*", 4),
    (".cache/kokoro*", 4),
    ("models", 3),
    ("Models", 3),
]
SKIP_DIRS = {"site-packages", "node_modules", "__pycache__", ".git", "dist-packages", "pylib", ".venv",
             "venv", "proc", "blobs"}
MAX_DIRS = 20000

_settings = None          # the app's Settings object, when bound
_scan_cache: list[Path] | None = None


def bind_settings(settings) -> None:
    """Use the app's live Settings object (so changes are saved together with everything else)."""
    global _settings
    _settings = settings


def _settings_file() -> Path:
    return config_dir() / "settings.json"


def configured_dir() -> str:
    if _settings is not None:
        return str(_settings.get(SETTING_KEY, "") or "")
    try:
        return str(json.loads(_settings_file().read_text(encoding="utf-8")).get(SETTING_KEY, "") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def set_configured_dir(path: str | Path | None) -> None:
    val = str(Path(path).expanduser()) if path else ""
    if _settings is not None:
        _settings.set(SETTING_KEY, val)
        try:
            _settings.save()
        except OSError:
            pass
        return
    f = _settings_file()
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[SETTING_KEY] = val
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(f)


def local_dir() -> Path:
    """Swale's own download location."""
    return models_dir() / "kokoro"


def _ok(p: Path, minimum: int) -> bool:
    try:
        return p.is_file() and p.stat().st_size >= minimum
    except OSError:
        return False


def is_valid_dir(d: str | Path | None) -> bool:
    if not d:
        return False
    d = Path(d).expanduser()
    return _ok(d / MODEL_NAME, MODEL_MIN) and _ok(d / VOICES_NAME, VOICES_MIN)


def same_dir(a: str | Path, b: str | Path) -> bool:
    try:
        return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()
    except OSError:
        return False


def local_present() -> bool:
    return is_valid_dir(local_dir())


def active_dir() -> Path:
    """Folder the engine loads from: the saved folder if it's valid, else Swale's own copy."""
    c = configured_dir()
    if c and is_valid_dir(c):
        return Path(c).expanduser()
    return local_dir()


def model_path() -> Path:
    return active_dir() / MODEL_NAME


def voices_path() -> Path:
    return active_dir() / VOICES_NAME


def models_ready() -> bool:
    return is_valid_dir(active_dir())


def local_files() -> list[Path]:
    d = local_dir()
    return [p for p in (d / MODEL_NAME, d / VOICES_NAME, d / (MODEL_NAME + ".part"), d / (VOICES_NAME + ".part"))
            if p.exists()]


def local_size_bytes() -> int:
    return sum(p.stat().st_size for p in local_files())


def _walk(root: Path, depth: int, found: list[Path], budget: list[int]) -> None:
    try:
        if not root.is_dir():
            return
    except OSError:
        return
    stack = [(root, 0)]
    while stack and budget[0] > 0:
        d, lvl = stack.pop()
        budget[0] -= 1
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        names = {e.name for e in entries}
        if MODEL_NAME in names and VOICES_NAME in names and is_valid_dir(d):
            found.append(d)
        if lvl >= depth:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False) and e.name not in SKIP_DIRS:
                    stack.append((Path(e.path), lvl + 1))
            except OSError:
                pass


def find_existing(home: str | Path | None = None, roots: list[tuple[str, int]] | None = None,
                  include_local: bool = False, use_cache: bool = True) -> list[Path]:
    """Folders that already hold both Kokoro files (exact sizes first). Swale's own copy is
    left out unless include_local=True."""
    global _scan_cache
    default_call = home is None and roots is None
    if default_call and use_cache and _scan_cache is not None:
        found = list(_scan_cache)
    else:
        home_p = Path(home).expanduser() if home else Path.home()
        found: list[Path] = []
        budget = [MAX_DIRS]
        for pattern, depth in (roots or SEARCH_ROOTS):
            for root in sorted(home_p.glob(pattern)):
                _walk(root, depth, found, budget)
        uniq: list[Path] = []
        for f in found:
            if not any(same_dir(f, u) for u in uniq):
                uniq.append(f)

        def rank(p: Path) -> tuple:
            exact = ((p / MODEL_NAME).stat().st_size == MODEL_BYTES and
                     (p / VOICES_NAME).stat().st_size == VOICES_BYTES)
            return (not exact, len(p.parts), str(p))
        found = sorted(uniq, key=rank)
        if default_call:
            _scan_cache = list(found)
    if not include_local:
        found = [f for f in found if not same_dir(f, local_dir())]
    return found


def clear_cache() -> None:
    global _scan_cache
    _scan_cache = None


def adopt_existing(log=None, **kw) -> Path | None:
    """If Swale has no usable model yet, point it at an existing copy. Returns the folder used."""
    if models_ready():
        return None
    for d in find_existing(**kw):
        set_configured_dir(d)
        if log:
            log(f"Reusing the Kokoro model files already in {d} - skipping the {SIZE_TEXT} download.")
        return d
    return None


@dataclass
class DuplicateInfo:
    local: Path
    files: list[Path]
    size: int
    other: Path          # the copy Swale keeps using


def duplicate_info(**kw) -> DuplicateInfo | None:
    """Swale's own copy, when another valid copy exists elsewhere (so it can safely go)."""
    if not local_present():
        return None
    c = configured_dir()
    other: Path | None = None
    if c and is_valid_dir(c) and not same_dir(c, local_dir()):
        other = Path(c).expanduser()
    else:
        found = find_existing(**kw)
        other = found[0] if found else None
    if other is None:
        return None
    return DuplicateInfo(local_dir(), local_files(), local_size_bytes(), other)


def delete_local_copy(dup: DuplicateInfo) -> int:
    """Switch to the other copy, then delete only Swale's own model files. Returns bytes freed."""
    if not is_valid_dir(dup.other):
        raise RuntimeError("The other copy is missing - keeping Swale's own files.")
    set_configured_dir(dup.other)
    freed = 0
    for p in local_files():
        try:
            freed += p.stat().st_size
            p.unlink()
        except OSError:
            pass
    try:
        local_dir().rmdir()
    except OSError:
        pass
    return freed
