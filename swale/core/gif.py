"""GIF section: video -> GIF / animated WebP (two-pass palette), GIF / animated WebP -> MP4 / WebM.

All outputs can be trimmed (start / end), resized (width) and slowed down / sped up in frame rate.
GIFs use ffmpeg's palettegen + paletteuse in one go, so the colours are picked for this clip.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from swale.platform.base import kill_tree, popen_flags

OUTPUTS = ("gif", "webp", "mp4", "webm")
OUTPUT_LABELS = {"gif": "GIF", "webp": "Animated WebP", "mp4": "MP4 video", "webm": "WebM video"}
QUALITIES = ("high", "balanced", "small")
# GIF: (colours, palettegen stats mode, paletteuse dither)
GIF_Q = {"high": (256, "full", "sierra2_4a"), "balanced": (256, "diff", "sierra2_4a"),
         "small": (128, "diff", "bayer:bayer_scale=4")}
WEBP_Q = {"high": 85, "balanced": 70, "small": 50}
VIDEO_CRF = {"high": 18, "balanced": 23, "small": 28}
VIDEO_IN = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".flv", ".wmv", ".ts", ".mts", ".3gp", ".mpg",
            ".mpeg", ".ogv", ".gif", ".webp", ".apng", ".png"}


def fmt_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    m, s = divmod(sec, 60)
    return f"{int(m)}:{s:04.1f}"


def is_animated_webp(path: str | Path) -> bool:
    p = Path(path)
    if p.suffix.lower() != ".webp":
        return False
    try:
        with open(p, "rb") as f:
            head = f.read(64 * 1024)
        return b"ANIM" in head and b"ANMF" in head
    except OSError:
        return False


def webp_to_concat(src: str | Path, workdir: str | Path) -> tuple[Path, float, tuple[int, int]]:
    """Animated WebP -> PNG frames + an ffconcat list with each frame's own duration (older ffmpeg
    builds can't read animated WebP). Returns (concat file, total seconds, (w, h))."""
    from PIL import Image, ImageSequence
    wd = Path(workdir)
    lines = ["ffconcat version 1.0"]
    total = 0.0
    with Image.open(src) as im:
        size = im.size
        last = None
        for i, fr in enumerate(ImageSequence.Iterator(im)):
            dur = max(0.02, (fr.info.get("duration") or 100) / 1000.0)
            fp = wd / f"f{i:05d}.png"
            fr.convert("RGBA").save(fp)
            lines += [f"file '{fp.name}'", f"duration {dur:.3f}"]
            total += dur
            last = fp
        if last is not None:                # the concat demuxer needs the last file once more
            lines.append(f"file '{last.name}'")
    cf = wd / "frames.ffconcat"
    cf.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return cf, total, size


def scale_expr(width: int, even: bool = False) -> str:
    if width and width > 0:
        w = width - (width % 2) if even else width
        return f"scale={max(2, w)}:-2:flags=lanczos" if even else f"scale={max(2, w)}:-1:flags=lanczos"
    return "scale=trunc(iw/2)*2:trunc(ih/2)*2" if even else ""


def build_command(src: str, out: str, fmt: str, start: float = 0.0, end: float = 0.0, fps: float = 15,
                  width: int = 0, quality: str = "balanced", loop: bool = True,
                  input_args: list[str] | None = None) -> list[str]:
    """ffmpeg command for one GIF-section job. end=0: to the end of the clip; fps=0: keep."""
    q = quality if quality in QUALITIES else "balanced"
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    if end and end > start:
        cmd += ["-t", f"{end - start:.3f}"]
    cmd += (input_args or []) + ["-i", src]
    rate = f"fps={fps:g}" if fps and fps > 0 else ""
    if fmt == "gif":
        colors, stats, dither = GIF_Q[q]
        pre = ",".join(x for x in (rate, scale_expr(width)) if x) or "null"
        diff = ":diff_mode=rectangle" if q != "high" else ""
        fc = (f"[0:v]{pre},split[a][b];[a]palettegen=max_colors={colors}:stats_mode={stats}[p];"
              f"[b][p]paletteuse=dither={dither}{diff}")
        cmd += ["-filter_complex", fc, "-an", "-loop", "0" if loop else "-1", out]
    elif fmt == "webp":
        vf = ",".join(x for x in (rate, scale_expr(width)) if x)
        cmd += (["-vf", vf] if vf else []) + ["-an", "-c:v", "libwebp_anim", "-q:v", str(WEBP_Q[q]),
                                              "-compression_level", "6", "-loop", "0" if loop else "1", out]
    elif fmt in ("mp4", "webm"):
        vf = ",".join(x for x in (rate, scale_expr(width, even=True)) if x)
        cmd += ["-vf", vf or "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-pix_fmt", "yuv420p"]
        if fmt == "mp4":
            cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", str(VIDEO_CRF[q]), "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", out]
        else:
            cmd += ["-c:v", "libvpx-vp9", "-crf", str(VIDEO_CRF[q] + 9), "-b:v", "0", "-row-mt", "1",
                    "-deadline", "good", "-cpu-used", "4", "-c:a", "libopus", "-b:a", "160k", out]
    else:
        raise ValueError(f"Unknown output {fmt}")
    return cmd


def out_path(src: str | Path, fmt: str, out_dir: str = "") -> Path:
    s = Path(src)
    d = Path(out_dir).expanduser() if out_dir else s.parent
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{s.stem}.{fmt}"
    n = 2
    while p.exists() or p.resolve() == s.resolve():
        p = d / f"{s.stem} ({n}).{fmt}"
        n += 1
    return p


class GifJob(QObject):
    progress = Signal(float)          # 0..100
    log = Signal(str)
    done = Signal(str)                # output path
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, src: str, fmt: str, out: str, **kw) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(src, fmt, out, kw), daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._stop.set()
        kill_tree(self._proc)

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _run(self, src: str, fmt: str, out: str, kw: dict) -> None:
        from swale.core.converter import probe_duration
        tmp = None
        try:
            dur = float(kw.get("duration") or 0) or probe_duration(src)
            start, end = float(kw.get("start") or 0), float(kw.get("end") or 0)
            in_args: list[str] = []
            real_src = src
            if is_animated_webp(src):
                tmp = tempfile.mkdtemp(prefix="swale-webp-")
                self.log.emit("Reading the animated WebP frame by frame…")
                cf, dur, _size = webp_to_concat(src, tmp)
                real_src = str(cf)
                in_args = ["-f", "concat", "-safe", "0"]
            span = (end if end > start else dur) - start
            cmd = build_command(real_src, out, fmt, input_args=in_args, **{k: v for k, v in kw.items()
                                                                           if k in ("start", "end", "fps", "width",
                                                                                    "quality", "loop")})
            self.log.emit("$ " + " ".join(cmd))
            kwp = popen_flags()
            if os.name == "posix":
                kwp["start_new_session"] = True
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                          errors="replace", **kwp)
            err: list[str] = []
            proc = self._proc
            t = threading.Thread(target=lambda: err.extend(proc.stderr.readlines()), daemon=True)  # type: ignore
            t.start()
            for line in proc.stdout:  # type: ignore[union-attr]
                m = re.match(r"out_time_(?:us|ms)=(\d+)", line.strip())
                if m and span > 0:
                    self.progress.emit(min(99.0, int(m.group(1)) / 1e6 / span * 100))
            rc = proc.wait()
            t.join(5)
            for l in err[-12:]:
                self.log.emit(l.rstrip())
            if rc == 0 and Path(out).exists() and Path(out).stat().st_size > 0:
                self.progress.emit(100.0)
                self.done.emit(out)
            else:
                Path(out).unlink(missing_ok=True)
                self.failed.emit("Cancelled" if self._stop.is_set() else
                                 ([l.strip() for l in err if l.strip()] or [f"ffmpeg exited with {rc}"])[-1])
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))
        finally:
            self._proc = None
            if tmp:
                shutil.rmtree(tmp, ignore_errors=True)


def grab_frame(src: str, t: float, width: int = 640) -> bytes:
    """One PNG frame at `t` seconds (the preview when Qt Multimedia isn't available)."""
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", src,
           "-frames:v", "1", "-vf", f"scale='min({width},iw)':-2", "-f", "image2pipe", "-vcodec", "png", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30, **popen_flags())
        return r.stdout if r.returncode == 0 else b""
    except (OSError, subprocess.SubprocessError):
        return b""
