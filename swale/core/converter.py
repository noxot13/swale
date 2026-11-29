"""ffmpeg jobs: convert to any shared audio format, shrink video, or change container."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from swale.core import containers, coverart
from swale.core.audio import DEFAULT_FORMAT, ffmpeg_audio_args, format_ext
from swale.core.tools import (CPU_ENCODER, compiled_encoders, encoder_label, encoder_works, pick_encoder,
                              working_vaapi_device)
from swale.platform.base import kill_tree, popen_flags

# preset -> (GPU quality level (CQ/QP), CPU CRF, max short side, audio kbps)
# The size limit is the *short* side, so a portrait phone video (1080x1920) counts as 1080p.
SHRINK_PRESETS = {
    "high": (24, 21, None, 320),
    "balanced": (28, 24, 1080, 320),
    "small": (33, 28, 720, 320),
    "phone_hd": (30, 26, 1080, 320),
    "phone_small": (34, 29, 720, 320),
}
PRESET_FPS = {"phone_hd": 30, "phone_small": 30}      # phone presets also cap the frame rate
UPSCALE_TARGETS = (720, 1080, 1440, 2160)
VIDEO_CODECS = ("h264", "hevc", "av1", "vp9")
# quality presets for upscale / convert: (GPU CQ/QP, CPU CRF)
VIDEO_QUALITY = {"high": (22, 18), "balanced": (26, 22), "small": (31, 27)}
VIDEO_FORMATS = ("mp4", "mkv", "webm", "mov")
FORMAT_CODECS = {"mp4": ("h264", "hevc", "av1", "vp9"), "mkv": ("h264", "hevc", "av1", "vp9"),
                 "webm": ("vp9", "av1"), "mov": ("h264", "hevc")}
FORMAT_AUDIO = {"mp4": ("aac", "mp3", "opus", "copy"), "mkv": ("aac", "opus", "mp3", "copy"),
                "webm": ("opus", "copy"), "mov": ("aac", "mp3", "copy")}
SPEEDS = ("fast", "medium", "slow")
VIDEO_AUDIO = ("aac", "opus", "mp3", "copy")
DEFAULT_VIDEO_KBPS = 320
MP4_AUDIO_OK = {"aac", "mp3", "opus", "ac3", "eac3", "alac", "flac"}   # copyable into MP4 as-is
MEDIA_EXT = {".mp3", ".m4a", ".aac", ".flac", ".wav", ".ogg", ".opus", ".wma", ".webm", ".mp4", ".mkv",
             ".mov", ".avi", ".flv", ".wmv", ".m4v", ".ts", ".mts", ".3gp", ".mpg", ".mpeg", ".aiff", ".alac"}
REMUX_TARGETS = ("mp4", "mkv", "mov", "webm")


class RemuxMisfit(RuntimeError):
    """The streams don't fit the new container without re-encoding (the message says why)."""


def probe_duration(path: str) -> float:
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                            "default=nw=1:nk=1", path], capture_output=True, text=True, timeout=30,
                           **popen_flags())
        return float(r.stdout.strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def unique_path(p: Path) -> Path:
    if not p.exists():
        return p
    n = 2
    while True:
        q = p.with_name(f"{p.stem} ({n}){p.suffix}")
        if not q.exists():
            return q
        n += 1


@dataclass
class Job:
    src: str
    mode: str = "audio"            # audio | shrink | upscale | convert | remux   ("mp3" accepted as audio)
    quality: str = DEFAULT_FORMAT  # audio format key, or shrink preset
    out_dir: str = ""              # "" = next to the source file
    encoder: str = "auto"          # auto | gpu | cpu | concrete ffmpeg encoder name
    rate: int = 48000              # 0 = keep original
    channels: int = 2              # 0 = keep original
    remux_to: str = "mp4"
    # Video (shrink / upscale) - "Advanced" overrides; 0 / "" = use the preset
    crf: int = 0                   # CRF (CPU) / CQ (GPU), lower = better
    short_side: int = 0            # target short side in pixels; -1 = keep original size
    fps: int = 0                   # frame-rate cap (only lowers it)
    vcodec: str = "h264"           # h264 | hevc | av1
    speed: str = "medium"          # fast | medium | slow
    acodec: str = "aac"            # aac | opus | mp3 | copy (= keep original audio)
    akbps: int = DEFAULT_VIDEO_KBPS
    upscale_to: int = 1080         # mode "upscale": short side to reach (Lanczos)
    vformat: str = "mp4"           # shrink / upscale / convert output: mp4 | mkv | webm | mov
    vquality: str = "balanced"     # upscale / convert quality preset: high | balanced | small


def scale_filter(short: int | None, mode: str = "cap") -> str:
    """Lanczos scale on the *short* side. mode 'cap' only shrinks, 'up' only enlarges."""
    if not short:
        return ""
    fn = "min" if mode == "cap" else "max"
    return (f"scale='if(gte(iw,ih),-2,{fn}({short},iw))':'if(gte(iw,ih),{fn}({short},ih),-2)'"
            ":flags=lanczos")


def codec_encoder(enc: str, codec: str) -> str:
    """Map an H.264 encoder name to the same hardware family for HEVC / AV1."""
    if codec == "h264":
        return enc
    if codec == "vp9":                       # VP9: the CPU encoder (hardware VP9 encoders are rare)
        return CPU_CODECS["vp9"]
    if enc == CPU_ENCODER or not enc.startswith("h264_"):
        return CPU_CODECS[codec]
    return f"{codec}_{enc.split('_', 1)[1]}"


CPU_CODECS = {"h264": CPU_ENCODER, "hevc": "libx265", "av1": "libsvtav1", "vp9": "libvpx-vp9"}
_VPX_SPEED = {"fast": "5", "medium": "3", "slow": "1"}


def format_codec(fmt: str, vcodec: str) -> str:
    """The video codec actually used for an output format (WebM: VP9 / AV1, MOV: H.264 / H.265)."""
    ok = FORMAT_CODECS.get(fmt, FORMAT_CODECS["mp4"])
    if vcodec in ok:
        return vcodec
    return ok[0]


def format_audio(fmt: str, acodec: str) -> str:
    ok = FORMAT_AUDIO.get(fmt, FORMAT_AUDIO["mp4"])
    return acodec if acodec in ok else ok[0]
_NV_SPEED = {"fast": "p3", "medium": "p5", "slow": "p7"}
_QSV_SPEED = {"fast": "faster", "medium": "medium", "slow": "slower"}
_AMF_SPEED = {"fast": "speed", "medium": "balanced", "slow": "quality"}
_SVT_SPEED = {"fast": "10", "medium": "8", "slow": "5"}


def _video_encoder_args(enc: str, q: int, crf: int, maxh: int | None, *, speed: str = "medium",
                        filters: list[str] | None = None, upscale: int | None = None) -> tuple[list[str], list[str]]:
    """(input-side args, output-side args) for a given encoder.
    `maxh` caps the short side; `upscale` enlarges the short side (Lanczos)."""
    chain = [f for f in ([scale_filter(upscale, "up") if upscale else scale_filter(maxh)] + (filters or [])) if f]
    pre: list[str] = []
    if enc.endswith("_vaapi"):
        dev = working_vaapi_device() or "/dev/dri/renderD128"
        pre = ["-vaapi_device", dev]
        vf = ",".join(chain + ["format=nv12", "hwupload"])
        return pre, ["-vf", vf, "-c:v", enc, "-rc_mode", "CQP", "-qp", str(q)]
    vf = ["-vf", ",".join(chain)] if chain else []
    sp = speed if speed in SPEEDS else "medium"
    if enc.endswith("_nvenc"):
        v = ["-c:v", enc, "-preset", _NV_SPEED[sp], "-rc", "vbr", "-cq", str(q), "-b:v", "0"]
    elif enc.endswith("_amf"):
        v = ["-c:v", enc, "-quality", _AMF_SPEED[sp], "-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q)]
    elif enc.endswith("_qsv"):
        v = ["-c:v", enc, "-preset", _QSV_SPEED[sp], "-global_quality", str(q)]
    elif enc.endswith("_videotoolbox"):
        v = ["-c:v", enc, "-q:v", str(max(1, min(100, 100 - q)))]
    elif enc == "libx265":
        v = ["-c:v", "libx265", "-preset", sp, "-crf", str(crf), "-tag:v", "hvc1"]
    elif enc == "libsvtav1":
        v = ["-c:v", "libsvtav1", "-preset", _SVT_SPEED[sp], "-crf", str(min(63, crf + 8))]
    elif enc == "libvpx-vp9":
        v = ["-c:v", "libvpx-vp9", "-crf", str(min(63, crf + 9)), "-b:v", "0", "-row-mt", "1",
             "-deadline", "good", "-cpu-used", _VPX_SPEED[sp]]
    else:
        v = ["-c:v", CPU_ENCODER, "-preset", sp, "-crf", str(crf)]
    if enc.startswith("hevc_") and not enc.endswith("_vaapi"):
        v += ["-tag:v", "hvc1"]
    return pre, vf + v + ["-pix_fmt", "yuv420p"]


def source_fps(info: dict) -> float:
    main, _ = coverart.video_streams(info or {})
    if not main:
        return 0.0
    rate = main[0].get("avg_frame_rate") or main[0].get("r_frame_rate") or "0/1"
    try:
        n, d = rate.split("/")
        return float(n) / float(d) if float(d) else 0.0
    except ValueError:
        return 0.0


def video_audio_args(job: "Job", fallback: bool = False) -> list[str]:
    """Audio for shrink/upscale: AAC 320k by default; 'copy' keeps the original stream
    (with `fallback` the copy is replaced by AAC 320k)."""
    fmt = job.vformat if job.vformat in VIDEO_FORMATS else "mp4"
    ac = format_audio(fmt, job.acodec if job.acodec in VIDEO_AUDIO else "aac")
    kb = int(job.akbps or DEFAULT_VIDEO_KBPS)
    if ac == "copy" and not fallback:
        return ["-c:a", "copy"]
    if ac == "copy":
        ac, kb = ("opus" if fmt == "webm" else "aac"), DEFAULT_VIDEO_KBPS
    codec = {"aac": "aac", "opus": "libopus", "mp3": "libmp3lame"}[ac]
    if ac == "opus":
        kb = min(kb, 510)
    args = ["-c:a", codec, "-b:a", f"{kb}k"]
    rate = 48000 if ac == "opus" else job.rate
    if rate:
        args += ["-ar", str(rate)]
    if job.channels:
        args += ["-ac", str(job.channels)]
    return args


def resolve_encoder(choice: str) -> str:
    if choice in ("auto", "gpu", "cpu"):
        return pick_encoder(choice)
    return choice


def _stream_specific(vargs: list[str]) -> list[str]:
    """Pin video encoder options to output stream v:0 so a copied cover stream isn't touched."""
    out = []
    for a in vargs:
        out.append({"-c:v": "-c:v:0", "-vf": "-filter:v:0", "-pix_fmt": "-pix_fmt:v:0",
                    "-tag:v": "-tag:v:0"}.get(a, a))
    return out


def build_job_command_ex(job: Job, encoder: str | None = None, *, remux_subs: bool = True,
                         info: dict | None = None, workdir: str | None = None,
                         covers: bool = True, audio_fallback: bool = False) -> tuple[list[str], Path, str]:
    """-> (ffmpeg command, output path, cover note).

    `info` is the ffprobe dict of the source and `workdir` a temp folder for the cover image;
    without them (or with covers=False) no cover art is handled.
    """
    src = Path(job.src)
    out_dir = Path(job.out_dir).expanduser() if job.out_dir else src.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    mode = "audio" if job.mode == "mp3" else job.mode
    head = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats"]
    use_covers = bool(covers and info and workdir)
    main, pics = coverart.video_streams(info or {})
    note = ""
    if mode == "audio":
        fmt = job.quality if not job.quality.isdigit() else f"mp3_{job.quality}"
        ext = format_ext(fmt)
        out = unique_path(out_dir / f"{src.stem}.{ext}")
        extra_in: list[str] = []
        cover_args: list[str] = []
        if use_covers and ext in coverart.COVER_EXTS:
            img, note = coverart.cover_for(src, info or {}, workdir or "")
            if img:
                extra_in, cover_args = coverart.audio_cover_args(ext, img, 1, workdir or "",
                                                                 coverart.source_tags(info or {}))
        if not cover_args:
            cover_args = ["-vn"]
            note = ""
        return head + ["-i", str(src), *extra_in, "-map", "0:a:0", *cover_args, "-map_metadata", "0",
                       *ffmpeg_audio_args(fmt, job.rate or None, job.channels or None), str(out)], out, note
    if mode == "remux":
        target = job.remux_to if job.remux_to in REMUX_TARGETS else "mp4"
        if info and not containers.fits(info, target):
            raise RemuxMisfit(containers.explain(info, target))
        out = out_dir / f"{src.stem}.{target}"
        if out.resolve() == src.resolve() or out.exists():
            out = unique_path(out_dir / f"{src.stem} (remux).{target}")
        if info:
            maps = [x for s_ in main for x in ("-map", f"0:{s_['index']}")]
        else:
            maps = ["-map", "0:v?"]
        maps += ["-map", "0:a?"]
        sub: list[str] = []
        if remux_subs:
            maps += ["-map", "0:s?"]
            sub = {"mp4": ["-c:s", "mov_text"], "mov": ["-c:s", "mov_text"], "webm": ["-c:s", "webvtt"]}.get(target, [])
        if target == "mkv" and info:
            maps += ["-map", "0:t?"]          # fonts and other attachments
        extra_in, post = [], []
        if use_covers and pics and target != "webm":          # WebM has no place for a cover picture
            img = coverart.extract_attached_pic(src, pics[0], workdir or "")
            if img:
                note = "embedded"
                if target in ("mp4", "mov"):
                    k = len(main)
                    extra_in = ["-i", str(img)]
                    maps += ["-map", "1:v:0"]
                    post = [f"-c:v:{k}", "copy", f"-disposition:v:{k}", "attached_pic"]
                else:
                    t = coverart.attachment_count(info or {})
                    mime = "image/png" if img.suffix == ".png" else "image/jpeg"
                    post = ["-attach", str(img), f"-metadata:s:t:{t}", f"mimetype={mime}",
                            f"-metadata:s:t:{t}", f"filename=cover{img.suffix}"]
        extra = ["-movflags", "+faststart"] if target in ("mp4", "mov") else []
        if target == "mp4" and any(st.get("codec_name") == "hevc" for st in main):
            extra += ["-tag:v:0", "hvc1"]
        return head + ["-i", str(src), *extra_in, *maps, "-c", "copy", *sub, *post, "-map_metadata", "0",
                       *extra, str(out)], out, note
    # shrink / upscale
    q, crf, maxh, _akbps = SHRINK_PRESETS.get(job.quality, SHRINK_PRESETS["balanced"])
    if job.crf:
        q = crf = int(job.crf)
    if job.short_side == -1:
        maxh = None
    elif job.short_side:
        maxh = int(job.short_side)
    up = int(job.upscale_to or 1080) if mode == "upscale" else None
    if mode in ("upscale", "convert"):
        q, crf = (job.crf, job.crf) if job.crf else VIDEO_QUALITY.get(job.vquality, VIDEO_QUALITY["balanced"])
    if up:
        maxh = None
    elif mode == "convert" and not job.short_side:
        maxh = None                                              # convert: keep the size unless asked
    cap = int(job.fps or PRESET_FPS.get(job.quality, 0) if mode == "shrink" else job.fps or 0)
    filters = []
    if cap and (not info or source_fps(info) > cap + 0.01):
        filters.append(f"fps={cap}")
    fmt = job.vformat if job.vformat in VIDEO_FORMATS else "mp4"
    codec = format_codec(fmt, job.vcodec if job.vcodec in VIDEO_CODECS else "h264")
    enc = encoder or codec_encoder(resolve_encoder(job.encoder), codec)
    pre, vargs = _video_encoder_args(enc, q, crf, maxh, speed=job.speed, filters=filters, upscale=up)
    tag = f" ({up}p)" if up else (" (converted)" if mode == "convert" else " (small)")
    out = unique_path(out_dir / f"{src.stem}{tag}.{fmt}")
    src_ac = next((st.get("codec_name") for st in (info or {}).get("streams", [])
                   if st.get("codec_type") == "audio"), None)
    copy_ok = src_ac is None or (src_ac in MP4_AUDIO_OK if fmt == "mp4" else
                                 fmt == "mkv" or src_ac in containers.AUDIO_OK.get(fmt, set()))
    aargs = video_audio_args(job, fallback=audio_fallback or not copy_ok)
    vmap = ["-map", f"0:{main[0]['index']}"] if (info and main) else ["-map", "0:v:0?"]
    extra_in, cover_map, post = [], [], []
    if use_covers and pics and fmt in ("mp4", "mov", "mkv"):
        img = coverart.extract_attached_pic(src, pics[0], workdir or "")
        if img:
            note = "embedded"
            if fmt == "mkv":
                mime = "image/png" if img.suffix == ".png" else "image/jpeg"
                post = ["-attach", str(img), "-metadata:s:t:0", f"mimetype={mime}",
                        "-metadata:s:t:0", f"filename=cover{img.suffix}"]
            else:
                extra_in = ["-i", str(img)]
                cover_map = ["-map", "1:v:0"]
                vargs = _stream_specific(vargs)
                post = ["-c:v:1", "copy", "-disposition:v:1", "attached_pic"]
    if enc == "libvpx-vp9" or fmt == "webm":
        vargs = [a for a in vargs if a != "hvc1"]
        while "-tag:v" in vargs:
            i = vargs.index("-tag:v")
            del vargs[i:i + 2]
    tail = ["-movflags", "+faststart"] if fmt in ("mp4", "mov") else []
    return head + pre + ["-i", str(src), *extra_in, *vmap, "-map", "0:a?", *cover_map, *vargs, *post,
                         *aargs, *tail, str(out)], out, note


def build_job_command(job: Job, encoder: str | None = None, *, remux_subs: bool = True,
                      info: dict | None = None, workdir: str | None = None,
                      covers: bool = True) -> tuple[list[str], Path]:
    cmd, out, _note = build_job_command_ex(job, encoder, remux_subs=remux_subs, info=info, workdir=workdir,
                                           covers=covers)
    return cmd, out


class Converter(QObject):
    job_started = Signal(int, str)        # index, source
    progress = Signal(int, float)         # index, percent
    job_done = Signal(int, str)           # index, output path
    job_failed = Signal(int, str)         # index, message
    log = Signal(str)
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self.used_encoders: list[str] = []
        self.misfits: list[int] = []

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, jobs: list[Job]) -> None:
        if self.running:
            return
        self._stop.clear()
        self.used_encoders = []
        self.misfits: list[int] = []          # remux jobs whose streams don't fit the new container
        self._thread = threading.Thread(target=self._run, args=(jobs,), daemon=True)
        self._thread.start()

    def cancel(self) -> None:
        self._stop.set()
        kill_tree(self._proc)

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _run(self, jobs: list[Job]) -> None:
        for i, job in enumerate(jobs):
            if self._stop.is_set():
                break
            self.job_started.emit(i, job.src)
            mode = "audio" if job.mode == "mp3" else job.mode
            if mode in ("shrink", "upscale", "convert"):
                codec = format_codec(job.vformat if job.vformat in VIDEO_FORMATS else "mp4",
                                     job.vcodec if job.vcodec in VIDEO_CODECS else "h264")
                cpu = CPU_CODECS[codec]
                enc = codec_encoder(resolve_encoder(job.encoder), codec)
                if enc != cpu and not encoder_works(enc):
                    self.log.emit(f"{encoder_label(enc)} isn't working on this computer - retrying on the CPU "
                                  f"({cpu}).")
                    enc = cpu
                if enc == cpu and cpu not in compiled_encoders() and compiled_encoders():
                    self.job_failed.emit(i, f"This ffmpeg can't encode {codec.upper()} ({cpu} missing) - "
                                            "pick H.264 under Advanced.")
                    continue
                self.log.emit(f"Encoder: {encoder_label(enc)}")
                ok, msg = self._one(i, job, encoder=enc)
                if not ok and enc != cpu and not self._stop.is_set():
                    self.log.emit(f"{encoder_label(enc)} failed - retrying on the CPU ({cpu}).")
                    enc = cpu
                    ok, msg = self._one(i, job, encoder=enc)
                if not ok and job.acodec == "copy" and not self._stop.is_set():
                    fmtl = containers.FORMAT_LABELS.get(job.vformat, "MP4")
                    alt = "Opus" if job.vformat == "webm" else "AAC"
                    self.log.emit(f"The original audio doesn't fit in a {fmtl} - using {alt} 320 kbps instead.")
                    ok, msg = self._one(i, job, encoder=enc, audio_fallback=True)
                self.used_encoders.append(enc)
            elif mode == "remux":
                try:
                    ok, msg = self._one(i, job)
                except RemuxMisfit as e:
                    self.misfits.append(i)
                    self.job_failed.emit(i, str(e))
                    continue
                if not ok and not self._stop.is_set():
                    self.log.emit("Some streams (usually subtitles) don't fit the new container - "
                                  "retrying without them.")
                    ok, msg = self._one(i, job, remux_subs=False)
            else:
                ok, msg = self._one(i, job)
            (self.job_done if ok else self.job_failed).emit(i, msg)
        self.finished.emit()

    def _one(self, i: int, job: Job, encoder: str | None = None, remux_subs: bool = True,
             audio_fallback: bool = False) -> tuple[bool, str]:
        info = coverart.probe(job.src)
        dur = coverart.duration_of(info) or probe_duration(job.src)
        with tempfile.TemporaryDirectory(prefix="swale-conv-") as td:
            ok, msg, note = self._attempt(i, job, dur, encoder, remux_subs, info, td, covers=True,
                                          audio_fallback=audio_fallback)
            if not ok and note and not self._stop.is_set():
                self.log.emit("Couldn't add the cover art - converting again without it.")
                ok, msg, note = self._attempt(i, job, dur, encoder, remux_subs, info, td, covers=False,
                                              audio_fallback=audio_fallback)
        if ok and note:
            self.log.emit("Cover art: " + ("kept from the source" if note == "embedded"
                                           else "made from a video frame"))
        return ok, msg

    def _attempt(self, i: int, job: Job, dur: float, encoder: str | None, remux_subs: bool, info: dict,
                 workdir: str, covers: bool, audio_fallback: bool = False) -> tuple[bool, str, str]:
        try:
            cmd, out, note = build_job_command_ex(job, encoder, remux_subs=remux_subs, info=info or None,
                                                  workdir=workdir, covers=covers, audio_fallback=audio_fallback)
        except OSError as e:
            return False, str(e), ""
        ok, msg = self._exec(i, cmd, out, dur)
        return ok, msg, note

    def _exec(self, i: int, cmd: list[str], out: Path, dur: float) -> tuple[bool, str]:
        self.log.emit("$ " + " ".join(cmd))
        kw = popen_flags()
        if os.name == "posix":
            kw["start_new_session"] = True
        try:
            self._proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                          errors="replace", **kw)
        except OSError as e:
            return False, f"Couldn't start ffmpeg: {e}"
        err_lines: list[str] = []
        proc = self._proc
        t = threading.Thread(target=lambda: err_lines.extend(proc.stderr.readlines()), daemon=True)  # type: ignore
        t.start()
        for line in proc.stdout:  # type: ignore[union-attr]
            m = re.match(r"out_time_(?:us|ms)=(\d+)", line.strip())
            if m and dur > 0:
                self.progress.emit(i, min(100.0, int(m.group(1)) / 1e6 / dur * 100))
        rc = proc.wait()
        t.join(5)
        tail = [l.rstrip() for l in err_lines[-15:]]
        for l in tail:
            self.log.emit(l)
        if rc == 0:
            self.progress.emit(i, 100.0)
            return True, str(out)
        if out.exists():
            out.unlink(missing_ok=True)
        if self._stop.is_set():
            return False, "Cancelled"
        return False, (tail[-1] if tail else f"ffmpeg exited with {rc}")
