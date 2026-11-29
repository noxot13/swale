"""One Generate press: queue the run(s), follow progress over the websocket, save the pictures."""
from __future__ import annotations

import copy
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import workflows as wf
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


LOADERS = {"ckpt": "Loading the checkpoint…", "unet": "Loading the diffusion model…", "model": "Loading the model…",
           "clip": "Loading the text encoder…", "vae": "Loading the VAE…", "pos": "Reading the prompt…",
           "neg": "Reading the negative prompt…", "decode": "Turning it into a picture…",
           "save": "Saving…"}


def unique_path(folder: Path, stem: str, ext: str = ".png") -> Path:
    p = folder / f"{stem}{ext}"
    n = 2
    while p.exists():
        p = folder / f"{stem} ({n}){ext}"
        n += 1
    return p


def run(client: ComfyClient, settings: dict, info: dict, out_dir: Path, prefix: str,
        progress: Callable[[float, str], None], on_image: Callable[[Result], None],
        cancel: threading.Event) -> list[Result]:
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
        for r in range(runs):
            if cancel.is_set():
                raise Cancelled()
            seed = wf.new_seed() if (s.get("random_seed", True) and r) else seed0 + r
            graph = wf.build_graph(s, seed, info)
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
            outputs = _follow(client, pid, s, progress, cancel, label, r, runs)
            snap = copy.deepcopy(s)
            snap["seed"] = seed
            for i, img in enumerate(outputs):
                data = client.view(img.get("filename", ""), img.get("subfolder", ""), img.get("type", "temp"))
                stamp = time.strftime("%Y%m%d-%H%M%S")
                path = unique_path(out_dir, f"{prefix or 'Swale'}_{stamp}_{seed}" + (f"_{i + 1}" if len(outputs) > 1 else ""))
                path.write_bytes(data)
                res = Result(str(path), seed, snap)
                results.append(res)
                on_image(res)
    finally:
        client.close()
    progress(100.0, f"Done - {len(results)} picture{'s' if len(results) != 1 else ''} saved")
    return results


def _follow(client: ComfyClient, pid: str, s: dict, progress, cancel: threading.Event, label: str,
            r: int, runs: int) -> list[dict]:
    """Wait for one prompt to finish; returns its images ([{filename, subfolder, type}])."""
    images: list[dict] = []
    span = 100.0 / runs
    base = r * span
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
                    progress(base + span * (0.95 if node in ("decode", "save") else 0.02), label + LOADERS[node])
            elif typ == "progress":
                v, mx = int(d.get("value", 0)), max(1, int(d.get("max", 1)))
                progress(base + span * (0.05 + 0.9 * v / mx), label + f"Step {v} of {mx}")
            elif typ == "executed" and d.get("prompt_id") == pid:
                images += (d.get("output") or {}).get("images") or []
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
            for out in (h.get("outputs") or {}).values():
                images += out.get("images") or []
        except ComfyError:
            pass
    if not images:
        raise GenerateError("ComfyUI finished but returned no picture.")
    return images
