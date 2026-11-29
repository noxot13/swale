"""Picture converter: PNG, JPG, WebP, AVIF, HEIC, BMP, TIFF, ICO and still GIF, in any direction.

Nothing is changed unless you ask for it: metadata (EXIF, colour profile) is kept unless "Strip
metadata" is ticked, pictures keep their size unless a resize is picked. ICO files carry every size
you tick (16-256 px, made square by padding or cropping, small sizes sharpened if you like), and a
"Linux icon set" is one PNG per hicolor size, ready for ~/.local/share/icons.

Uses Pillow (+ pillow-heif for HEIC). ``capabilities()`` says what this computer can read and write.
"""
from __future__ import annotations

import io
import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, Signal

FORMATS = ("png", "jpg", "webp", "avif", "heic", "bmp", "tiff", "ico", "gif", "iconset")
LABELS = {"png": "PNG", "jpg": "JPG", "webp": "WebP", "avif": "AVIF", "heic": "HEIC", "bmp": "BMP",
          "tiff": "TIFF", "ico": "ICO (Windows icon)", "gif": "GIF (still picture)",
          "iconset": "Linux icon set (PNG per size)"}
EXT = {"png": ".png", "jpg": ".jpg", "webp": ".webp", "avif": ".avif", "heic": ".heic", "bmp": ".bmp",
       "tiff": ".tiff", "ico": ".ico", "gif": ".gif", "iconset": ""}
PIL_NAME = {"png": "PNG", "jpg": "JPEG", "webp": "WEBP", "avif": "AVIF", "heic": "HEIF", "bmp": "BMP",
            "tiff": "TIFF", "ico": "ICO", "gif": "GIF"}
LOSSY = {"jpg", "webp", "avif", "heic"}
NO_ALPHA = {"jpg", "bmp"}
IN_EXT = {".png", ".jpg", ".jpeg", ".jfif", ".jpe", ".webp", ".avif", ".heic", ".heif", ".hif", ".bmp", ".dib",
          ".tif", ".tiff", ".ico", ".gif", ".tga", ".ppm", ".pgm", ".pbm", ".pcx", ".qoi", ".jp2", ".icns", ".dds",
          ".psd", ".xbm", ".apng"}
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
HICOLOR_SIZES = (16, 22, 24, 32, 48, 64, 96, 128, 256, 512)
RESIZE_MODES = ("none", "longest", "percent", "width", "height", "exact")


@dataclass
class ImageJob:
    src: str
    fmt: str = "png"
    out_dir: str = ""                  # "" = next to the original
    quality: int = 90                  # lossy formats (JPG / WebP / AVIF / HEIC)
    lossless: bool = False             # WebP / AVIF / HEIC lossless
    resize: str = "none"               # none | longest | percent | width | height | exact
    size: int = 0                      # px (longest / width / height) or % (percent)
    width: int = 0                     # exact
    height: int = 0
    keep_aspect: bool = True           # exact: fit inside width x height
    strip: bool = False                # strip EXIF / XMP / colour profile - off unless asked
    background: str = "#ffffff"        # for formats without transparency
    ico_sizes: list[int] = field(default_factory=lambda: list(ICO_SIZES))
    square: str = "pad"                # pad | crop (ICO / icon set)
    sharpen: bool = True               # sharpen the small icon sizes (48 px and below)
    icon_name: str = ""                # icon set: file name (default: the picture's name)


def pillow():
    try:
        from PIL import Image
        return Image
    except ImportError:
        return None


_HEIF = None


def _heif() -> bool:
    global _HEIF  # noqa: PLW0603
    if _HEIF is None:
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
            _HEIF = True
        except Exception:  # noqa: BLE001
            _HEIF = False
    return _HEIF


def capabilities() -> dict[str, tuple[bool, str]]:
    """{format: (can write, why not)}."""
    Image = pillow()
    if Image is None:
        return {f: (False, "Needs Pillow (python-pillow).") for f in FORMATS}
    from PIL import features
    out = {}
    heif = _heif()
    for f in FORMATS:
        if f == "avif":
            ok = bool(features.check("avif")) if hasattr(features, "check") else False
            out[f] = (ok, "" if ok else "This Pillow has no AVIF support (Pillow 11.2 or newer has it).")
        elif f == "heic":
            out[f] = (heif, "" if heif else "Needs pillow-heif (python-pillow-heif).")
        elif f == "webp":
            ok = bool(features.check("webp"))
            out[f] = (ok, "" if ok else "This Pillow has no WebP support.")
        else:
            out[f] = (True, "")
    return out


def out_path(src: str | Path, fmt: str, out_dir: str = "", name: str = "") -> Path:
    s = Path(src)
    d = Path(out_dir).expanduser() if out_dir else s.parent
    d.mkdir(parents=True, exist_ok=True)
    stem = name or s.stem
    if fmt == "iconset":
        p = d / f"{stem} icons"
        n = 2
        while p.exists():
            p = d / f"{stem} icons ({n})"
            n += 1
        return p
    p = d / f"{stem}{EXT[fmt]}"
    n = 2
    while p.exists() or (p.resolve() == s.resolve()):
        p = d / f"{stem} ({n}){EXT[fmt]}"
        n += 1
    return p


def open_image(path: str | Path):
    Image = pillow()
    if Image is None:
        raise RuntimeError("Pictures need Pillow (python-pillow).")
    if Path(path).suffix.lower() in (".heic", ".heif", ".hif", ".avif"):
        _heif()
    im = Image.open(path)
    im.load()
    return im


def _meta(im, strip: bool) -> dict:
    if strip:
        return {}
    out = {}
    exif = im.info.get("exif") or (im.getexif().tobytes() if hasattr(im, "getexif") and len(im.getexif()) else None)
    if exif:
        out["exif"] = exif
    if im.info.get("icc_profile"):
        out["icc_profile"] = im.info["icc_profile"]
    if im.info.get("xmp"):
        out["xmp"] = im.info["xmp"]
    return out


def resized(im, job: ImageJob):
    from PIL import Image
    w, h = im.size
    nw, nh = w, h
    if job.resize == "longest" and job.size > 0:
        k = job.size / max(w, h)
        nw, nh = round(w * k), round(h * k)
    elif job.resize == "percent" and job.size > 0:
        nw, nh = round(w * job.size / 100), round(h * job.size / 100)
    elif job.resize == "width" and job.size > 0:
        nw, nh = job.size, round(h * job.size / w)
    elif job.resize == "height" and job.size > 0:
        nw, nh = round(w * job.size / h), job.size
    elif job.resize == "exact" and job.width > 0 and job.height > 0:
        if job.keep_aspect:
            k = min(job.width / w, job.height / h)
            nw, nh = round(w * k), round(h * k)
        else:
            nw, nh = job.width, job.height
    nw, nh = max(1, nw), max(1, nh)
    if (nw, nh) == (w, h):
        return im
    return im.resize((nw, nh), Image.LANCZOS)


def flatten(im, background: str):
    from PIL import Image
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, background or "#ffffff")
        bg.alpha_composite(rgba)
        return bg.convert("RGB")
    return im.convert("RGB") if im.mode not in ("RGB", "L") else im


def squared(im, how: str = "pad"):
    from PIL import Image
    im = im.convert("RGBA")
    w, h = im.size
    if w == h:
        return im
    if how == "crop":
        s = min(w, h)
        left, top = (w - s) // 2, (h - s) // 2
        return im.crop((left, top, left + s, top + s))
    s = max(w, h)
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    canvas.paste(im, ((s - w) // 2, (s - h) // 2))
    return canvas


def icon_sizes(im, sizes, sharpen: bool = True) -> dict[int, object]:
    from PIL import Image, ImageFilter
    out = {}
    for s in sorted(set(int(x) for x in sizes)):
        fr = im.resize((s, s), Image.LANCZOS)
        if sharpen and s <= 48:
            fr = fr.filter(ImageFilter.UnsharpMask(radius=0.6 if s <= 24 else 0.8, percent=90 if s <= 24 else 70,
                                                   threshold=1))
        out[s] = fr
    return out


def write_ico(frames: dict[int, object], path: str | Path) -> None:
    """A multi-size .ico with one PNG per size (Windows Vista and newer, every image viewer)."""
    blobs = []
    for s, fr in sorted(frames.items()):
        b = io.BytesIO()
        fr.save(b, "PNG", optimize=True)
        blobs.append((s, b.getvalue()))
    head = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries, data = b"", b""
    for s, png in blobs:
        dim = 0 if s >= 256 else s
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    Path(path).write_bytes(head + entries + data)


def read_ico_sizes(path: str | Path) -> list[int]:
    b = Path(path).read_bytes()
    _r, _t, n = struct.unpack("<HHH", b[:6])
    out = []
    for i in range(n):
        w = b[6 + 16 * i]
        out.append(256 if w == 0 else w)
    return sorted(out)


def convert(job: ImageJob) -> tuple[Path, str]:
    """Run one picture job. Returns (output path, note)."""
    caps = capabilities()
    ok, why = caps.get(job.fmt, (False, "Unknown format"))
    if not ok:
        raise RuntimeError(why)
    im = open_image(job.src)
    note = ""
    if getattr(im, "n_frames", 1) > 1:
        im.seek(0)
        note = "animated picture: first frame used (the GIF section keeps animations)"
    meta = _meta(im, job.strip)
    if job.fmt in ("ico", "iconset"):
        base = squared(im, job.square)
        if job.fmt == "ico":
            sizes = [s for s in job.ico_sizes if s in ICO_SIZES] or list(ICO_SIZES)
            out = out_path(job.src, "ico", job.out_dir, job.icon_name)
            write_ico(icon_sizes(base, sizes, job.sharpen), out)
            return out, note
        name = job.icon_name or Path(job.src).stem.lower().replace(" ", "-")
        root = out_path(job.src, "iconset", job.out_dir, job.icon_name)
        for s, fr in icon_sizes(base, HICOLOR_SIZES, job.sharpen).items():
            d = root / "hicolor" / f"{s}x{s}" / "apps"
            d.mkdir(parents=True, exist_ok=True)
            fr.save(d / f"{name}.png", "PNG", optimize=True)
        return root, note
    im = resized(im, job)
    fmt = job.fmt
    kw: dict = dict(meta)
    if fmt in NO_ALPHA:
        im = flatten(im, job.background)
    if fmt == "jpg":
        im = im.convert("RGB") if im.mode not in ("RGB", "L", "CMYK") else im
        kw.update(quality=int(job.quality), optimize=True, subsampling=0 if job.quality >= 90 else 2)
    elif fmt == "webp":
        kw.update(quality=int(job.quality), lossless=bool(job.lossless), method=5)
    elif fmt == "avif":
        kw.update(quality=100 if job.lossless else int(job.quality))
    elif fmt == "heic":
        kw.update(quality=-1 if job.lossless else int(job.quality))
        if job.lossless:
            kw["quality"] = -1
    elif fmt == "png":
        kw.update(optimize=True)
        kw.pop("xmp", None)
    elif fmt == "tiff":
        kw.update(compression="tiff_lzw")
        kw.pop("xmp", None)
    elif fmt == "gif":
        if im.mode not in ("P", "L"):
            has_alpha = im.mode in ("RGBA", "LA")
            im = im.convert("RGBA") if has_alpha else im.convert("RGB")
            im = im.quantize(colors=255 if has_alpha else 256, method=2 if has_alpha else 0, dither=1)
        kw = {}
    elif fmt == "bmp":
        kw = {}
    if fmt in ("webp", "avif", "heic") and im.mode not in ("RGB", "RGBA", "L", "LA"):
        im = im.convert("RGBA" if "A" in im.mode or "transparency" in im.info else "RGB")
    if fmt == "png" and im.mode == "CMYK":
        im = im.convert("RGB")
    out = out_path(job.src, fmt, job.out_dir)
    try:
        im.save(out, PIL_NAME[fmt], **kw)
    except (TypeError, ValueError, OSError):
        for k in ("xmp", "exif", "icc_profile"):           # an encoder that doesn't take some metadata
            kw.pop(k, None)
        im.save(out, PIL_NAME[fmt], **kw)
        if not job.strip:
            note = (note + "; " if note else "") + "this format couldn't take all the metadata"
    return out, note


class ImageConverter(QObject):
    job_started = Signal(int, str)
    job_done = Signal(int, str, str)       # index, output, note
    job_failed = Signal(int, str)
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, jobs: list[ImageJob]) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(jobs,), daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._stop.set()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _run(self, jobs: list[ImageJob]) -> None:
        for i, job in enumerate(jobs):
            if self._stop.is_set():
                break
            self.job_started.emit(i, job.src)
            try:
                out, note = convert(job)
                self.job_done.emit(i, str(out), note)
            except Exception as e:  # noqa: BLE001
                self.job_failed.emit(i, str(e) or type(e).__name__)
        self.finished.emit()
