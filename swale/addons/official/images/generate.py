"""One Generate press: queue the run(s), follow progress over the websocket, save the pictures."""
from __future__ import annotations

import copy
import hashlib
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import meta, workflows as wf
from .api import ComfyClient, ComfyError


class Cancelled(Exception):
    pass


class GenerateError(RuntimeError):
    def __init__(self, msg: str, hint: str = ""):
        super().__init__(msg)
        self.hint = hint


@dataclass
class Result:
    path: str
    seed: int
    settings: dict
    created: float = field(default_factory=time.time)
    kind: str = "final"                 # "final" | "base" (the un-upscaled picture of a hires job)


LOADERS = {"ckpt": "Loading the checkpoint…", "unet": "Loading the diffusion model…", "model": "Loading the model…",
           "clip": "Loading the text encoder…", "vae": "Loading the VAE…", "pos": "Reading the prompt…",
           "neg": "Reading the negative prompt…", "decode": "Turning it into a picture…",
           "save": "Saving…", "src": "Loading your picture…", "encode": "Reading your picture…",
           "up_loader": "Loading the upscale model…", "upscale": "Upscaling…", "resize": "Resizing for the hires pass…",
           "encode2": "Preparing the hires pass…", "decode2": "Turning it into a picture…",
           "composite": "Pasting the painted area back…"}


def unique_path(folder: Path, stem: str, ext: str = ".png") -> Path:
    p = folder / f"{stem}{ext}"
    n = 2
    while p.exists():
        p = folder / f"{stem} ({n}){ext}"
        n += 1
    return p


def _png_of(img) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba.data())


def prepare_inputs(client: ComfyClient, s: dict) -> dict | None:
    """Image to image / inpainting: shrink the starting picture (and the painted mask) to a working
    size and send them to ComfyUI. Returns build_graph's ``inputs`` (None for a new picture)."""
    mode = s.get("mode") or "txt2img"
    if mode == "txt2img":
        return None
    from PySide6.QtGui import QImage
    from PySide6.QtCore import Qt
    path = s.get("init_image") or ""
    if not path:
        raise GenerateError("Pick a starting picture first (Start from → Choose picture…).")
    img = QImage(path)
    if img.isNull():
        raise GenerateError(f"Can't open the starting picture: {path}")
    w, h = wf.fit_size(img.width(), img.height())
    work = img.convertToFormat(QImage.Format_RGB888)
    if (w, h) != (img.width(), img.height()):
        work = work.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    data = _png_of(work)
    out = {"size": (w, h)}
    try:
        out["image"] = client.upload_image(data, f"swale_{hashlib.sha1(data).hexdigest()[:16]}.png")
        if mode == "inpaint":
            m = QImage(s.get("mask_image") or "")
            if m.isNull():
                raise GenerateError("Paint over the part you want changed first (Paint area…).")
            m = m.convertToFormat(QImage.Format_Grayscale8).scaled(w, h, Qt.IgnoreAspectRatio,
                                                                   Qt.SmoothTransformation)
            if not mask_has_paint(m):
                raise GenerateError("The painted area is empty - paint over the part you want changed first.")
            md = _png_of(m.convertToFormat(QImage.Format_RGB888))
            out["mask"] = client.upload_image(md, f"swale_mask_{hashlib.sha1(md).hexdigest()[:16]}.png")
    except ComfyError as e:
        raise GenerateError(str(e)) from None
    return out


def mask_has_paint(m) -> bool:
    """True if a grayscale mask QImage has any painted (light) pixel."""
    step = max(1, min(m.width(), m.height()) // 256)
    for y in range(0, m.height(), step):
        line = bytes(m.constScanLine(y))[:m.width()]
        if max(line[::step] or b"\0") > 127:
            return True
    return False


def parse_preview(frame: bytes) -> bytes | None:
    """A ComfyUI binary websocket frame -> the preview picture's bytes (JPEG / PNG), or None.

    Layout: 4 bytes event (big-endian; 1 = preview image, 4 = preview image with metadata), then
    for 1: 4 bytes image type + the picture; for 4: 4 bytes metadata length + JSON + the picture."""
    import struct
    if not isinstance(frame, (bytes, bytearray)) or len(frame) < 8:
        return None
    ev = struct.unpack(">I", frame[:4])[0]
    if ev == 1:
        data = bytes(frame[8:])
    elif ev == 4:
        n = struct.unpack(">I", frame[4:8])[0]
        data = bytes(frame[8 + n:])
    else:
        return None
    if data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n":
        return data
    return None


def run(client: ComfyClient, settings: dict, info: dict, out_dir: Path, prefix: str,
        progress: Callable[[float, str], None], on_image: Callable[[Result], None],
        cancel: threading.Event, on_preview: Callable[[bytes], None] | None = None) -> list[Result]:
    s = wf.normalize(settings)
    runs = max(1, int(s.get("runs", 1)))
    seed0 = wf.new_seed() if s.get("random_seed", True) else int(s.get("seed", 0))
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Result] = []
    try:
        client.connect()
    except (ComfyError, OSError):
        client.close()                       # progress falls back to polling
    try:
        inputs = prepare_inputs(client, s)
        for r in range(runs):
            if cancel.is_set():
                raise Cancelled()
            seed = wf.new_seed() if (s.get("random_seed", True) and r) else seed0 + r
            try:
                graph = wf.build_graph(s, seed, info, inputs=inputs)
            except ValueError as e:
                raise GenerateError(str(e)) from None
            probs = wf.validate(graph, info)
            if probs:
                raise GenerateError("The job doesn't fit this ComfyUI:\n" + "\n".join(probs))
            try:
                pid = client.queue_prompt(graph)
            except ComfyError as e:
                if e.data.get("node_errors") or e.data.get("error"):
                    msg = wf.describe_node_errors(e.data)
                    raise GenerateError(msg, wf.hint_for(msg, s["type"])) from None
                raise GenerateError(str(e)) from None
            label = f"Picture set {r + 1} of {runs}: " if runs > 1 else ""
            outputs = _follow(client, pid, s, progress, cancel, label, r, runs, on_preview)
            snap = copy.deepcopy(s)
            snap["seed"] = seed
            snap["random_seed"] = False
            finals = [i for i in outputs if i.get("node") != "basepreview"]
            bases = [i for i in outputs if i.get("node") == "basepreview"] if s.get("hires_on") else []
            stamp = time.strftime("%Y%m%d-%H%M%S")
            for kind, group in (("base", bases), ("final", finals)):
                for i, img in enumerate(group):
                    data = client.view(img.get("filename", ""), img.get("subfolder", ""), img.get("type", "temp"))
                    data = meta.embed(data, {"app": "Swale AI Images", "seed": seed, "kind": kind, "settings": snap})
                    stem = f"{prefix or 'Swale'}_{stamp}_{seed}" + (f"_{i + 1}" if len(group) > 1 else "")
                    path = unique_path(out_dir, stem + ("_base" if kind == "base" else ""))
                    path.write_bytes(data)
                    res = Result(str(path), seed, snap, kind=kind)
                    results.append(res)
                    on_image(res)
    finally:
        client.close()
    n = sum(1 for x in results if x.kind == "final")
    progress(100.0, f"Done - {n} picture{'s' if n != 1 else ''} saved")
    return results


def _follow(client: ComfyClient, pid: str, s: dict, progress, cancel: threading.Event, label: str,
            r: int, runs: int, on_preview=None) -> list[dict]:
    """Wait for one prompt to finish; returns its images ([{filename, subfolder, type}])."""
    images: list[dict] = []
    span = 100.0 / runs
    base = r * span
    top = [base]

    def say(v: float, text: str) -> None:        # the bar never runs backwards (hires = two passes)
        top[0] = max(top[0], v)
        progress(top[0], text)
    progress(base, label + "Waiting for ComfyUI…")
    ws = client._ws
    last_poll = 0.0
    while True:
        if cancel.is_set():
            try:
                client.interrupt(pid)
                client.delete_queued([pid])
            except ComfyError:
                pass
            raise Cancelled()
        ev = None
        if ws is not None and not ws.closed:
            ev = ws.recv(0.4)
            if isinstance(ev, bytes):
                if on_preview is not None:
                    pic = parse_preview(ev)
                    if pic:
                        on_preview(pic)
                continue
        else:
            time.sleep(0.4)
        if isinstance(ev, str):
            import json
            try:
                msg = json.loads(ev)
            except ValueError:
                continue
            typ, d = msg.get("type"), msg.get("data") or {}
            if d.get("prompt_id") not in (None, pid):
                continue
            if typ == "executing":
                node = d.get("node")
                if node is None and d.get("prompt_id") == pid:
                    break
                if node in LOADERS:
                    late = ("decode2", "save") if s.get("hires_on") else ("decode", "save", "composite")
                    say(base + span * (0.95 if node in late else 0.02), label + LOADERS[node])
            elif typ == "progress":
                v, mx = int(d.get("value", 0)), max(1, int(d.get("max", 1)))
                if not s.get("hires_on"):
                    say(base + span * (0.05 + 0.9 * v / mx), label + f"Step {v} of {mx}")
                elif d.get("node") == "sampler2":
                    say(base + span * (0.65 + 0.3 * v / mx), label + f"Hires pass: step {v} of {mx}")
                else:
                    say(base + span * (0.05 + 0.6 * v / mx), label + f"Step {v} of {mx}")
            elif typ == "executed" and d.get("prompt_id") == pid:
                images += [dict(i, node=d.get("node")) for i in (d.get("output") or {}).get("images") or []]
            elif typ == "execution_error" and d.get("prompt_id") == pid:
                m = d.get("exception_message") or "ComfyUI hit an error."
                node = wf.nice_node(str(d.get("node_id") or ""))
                raise GenerateError(f"{node}: {m.strip()}", wf.hint_for(m, s["type"]))
            elif typ == "execution_interrupted" and d.get("prompt_id") == pid:
                raise Cancelled()
            elif typ == "execution_success" and d.get("prompt_id") == pid:
                break
            continue
        # no websocket news: every 2 s ask the history whether it finished
        if time.time() - last_poll > (2.0 if ws is not None and not ws.closed else 0.8):
            last_poll = time.time()
            try:
                h = client.history(pid)
            except ComfyError as e:
                raise GenerateError("Lost the connection to ComfyUI - did it stop? " + str(e)) from None
            if h:
                st = h.get("status") or {}
                if st.get("status_str") == "error":
                    m = next((x[1].get("exception_message", "") for x in st.get("messages", [])
                              if x and x[0] == "execution_error"), "ComfyUI hit an error.")
                    raise GenerateError(m.strip(), wf.hint_for(m, s["type"]))
                if st.get("completed") or h.get("outputs"):
                    break
    if not images:   # outputs from the history (cached runs don't always send 'executed')
        try:
            h = client.history(pid)
            for node, out in (h.get("outputs") or {}).items():
                images += [dict(i, node=node) for i in out.get("images") or []]
        except ComfyError:
            pass
    if not images:
        raise GenerateError("ComfyUI finished but returned no picture.")
    return images
