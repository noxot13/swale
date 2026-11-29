"""A stand-in for ComfyUI's HTTP + websocket API (no GPU, no torch), for Swale's AI Images tests.

    python tests/fake_comfy.py --port 8190 [--listen 127.0.0.1] [any ComfyUI flags]

Also works as a fake ComfyUI folder's main.py (see make_fake_root). Environment:
  FAKE_COMFY_MODE   ok (default) | crash (prints a torch import error and exits) | slow (steps take longer)
  FAKE_COMFY_ARGS   file to write sys.argv to (JSON)
  FAKE_COMFY_MODELS models folder reported by /internal/folder_paths
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import struct
import sys
import threading
import time
import uuid
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
OBJECT_INFO = json.loads((HERE / "fixtures" / "comfy_object_info.json").read_text())


def png(w: int = 8, h: int = 8, rgb=(92, 200, 176)) -> bytes:
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class State:
    def __init__(self):
        self.clients: dict[str, queue.Queue] = {}
        self.history: dict[str, dict] = {}
        self.interrupted: set[str] = set()
        self.prompts: list[dict] = []
        self.uploads: list[dict] = []           # pictures sent to /upload/image
        self.lock = threading.Lock()
        self.mode = os.environ.get("FAKE_COMFY_MODE", "ok")

    def uploaded_names(self) -> set:
        return {(u["subfolder"] + "/" if u["subfolder"] else "") + u["name"] for u in self.uploads}

    def send(self, cid: str, typ: str, data: dict) -> None:
        q = self.clients.get(cid)
        if q:
            q.put(json.dumps({"type": typ, "data": data}))


S = State()


def validate(graph: dict) -> dict:
    errs = {}
    for nid, node in graph.items():
        ct = node.get("class_type")
        spec = OBJECT_INFO.get(ct)
        if not spec:
            errs[nid] = {"errors": [{"message": "Node not found", "details": ct}], "class_type": ct}
            continue
        for grp in ("required", "optional"):
            for name, e in (spec["input"].get(grp) or {}).items():
                v = node["inputs"].get(name)
                if v is None:
                    if grp == "required":
                        errs.setdefault(nid, {"errors": [], "class_type": ct})["errors"].append(
                            {"message": "Required input is missing", "details": name})
                    continue
                if len(e) > 1 and isinstance(e[1], dict) and e[1].get("image_upload"):
                    if v not in S.uploaded_names():
                        errs.setdefault(nid, {"errors": [], "class_type": ct})["errors"].append(
                            {"message": "Invalid image file", "details": f"{name}: {v}"})
                    continue
                if isinstance(e[0], list) and not isinstance(v, list) and v not in e[0]:
                    errs.setdefault(nid, {"errors": [], "class_type": ct})["errors"].append(
                        {"message": "Value not in list", "details": f"{name}: '{v}' not in {e[0][:6]}"})
    return errs


def run_job(pid: str, graph: dict, cid: str) -> None:
    steps = int(graph.get("sampler", {}).get("inputs", {}).get("steps", 4))
    batch = int(graph.get("latent", {}).get("inputs", {}).get("batch_size", 0) or
                graph.get("repeat", {}).get("inputs", {}).get("amount", 1))
    S.send(cid, "execution_start", {"prompt_id": pid})
    for nid in graph:
        if nid == "sampler":
            continue
        S.send(cid, "executing", {"node": nid, "prompt_id": pid})
    # an Anima file loaded as a checkpoint has no CLIP: the same error real ComfyUI gives
    ck = graph.get("ckpt", {}).get("inputs", {}).get("ckpt_name", "")
    if "anima" in ck.lower() and graph.get("pos", {}).get("inputs", {}).get("clip", [""])[0] in ("ckpt", "clipskip", "lora1"):
        msg = "'NoneType' object has no attribute 'clone'"
        S.send(cid, "execution_error", {"prompt_id": pid, "node_id": "clipskip", "exception_message": msg})
        S.history[pid] = {"outputs": {}, "status": {"status_str": "error", "completed": False,
                                                    "messages": [["execution_error", {"exception_message": msg}]]}}
        return
    S.send(cid, "executing", {"node": "sampler", "prompt_id": pid})
    for i in range(1, steps + 1):
        if pid in S.interrupted or "*" in S.interrupted:
            S.interrupted.discard("*")
            S.send(cid, "execution_interrupted", {"prompt_id": pid})
            S.history[pid] = {"outputs": {}, "status": {"status_str": "error", "completed": False, "messages": []}}
            return
        time.sleep(0.25 if S.mode == "slow" else 0.01)
        S.send(cid, "progress", {"value": i, "max": steps, "prompt_id": pid, "node": "sampler"})
    if "sampler2" in graph:            # the hires pass: a second set of steps
        st2 = int(graph["sampler2"]["inputs"].get("steps", 4))
        for i in range(1, st2 + 1):
            time.sleep(0.01)
            S.send(cid, "progress", {"value": i, "max": st2, "prompt_id": pid, "node": "sampler2"})
    outputs = {}
    for nid, node in graph.items():     # every output node sends its pictures (base preview + final)
        if node.get("class_type") in ("SaveImage", "PreviewImage"):
            imgs = [{"filename": f"ComfyUI_temp_{pid[:6]}_{nid}_{n:05d}_.png", "subfolder": "", "type": "temp"}
                    for n in range(batch)]
            outputs[nid] = {"images": imgs}
            S.send(cid, "executed", {"node": nid, "output": {"images": imgs}, "prompt_id": pid})
    S.send(cid, "execution_success", {"prompt_id": pid})
    S.send(cid, "executing", {"node": None, "prompt_id": pid})
    S.history[pid] = {"outputs": outputs, "status": {"status_str": "success", "completed": True}}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        if (self.headers.get("Content-Type") or "").startswith("multipart/form-data"):
            return self._multipart(raw)
        return json.loads(raw or b"{}") if raw else {}

    def _multipart(self, raw: bytes) -> dict:
        ct = self.headers.get("Content-Type")
        boundary = ct.split("boundary=", 1)[1].strip().encode()
        out = {}
        for part in raw.split(b"--" + boundary):
            if b"\r\n\r\n" not in part:
                continue
            head, body = part.split(b"\r\n\r\n", 1)
            body = body[:-2] if body.endswith(b"\r\n") else body
            h = head.decode("utf-8", "replace")
            name = h.split('name="', 1)[1].split('"', 1)[0] if 'name="' in h else ""
            if 'filename="' in h:
                out[name] = {"filename": h.split('filename="', 1)[1].split('"', 1)[0], "data": body}
            else:
                out[name] = body.decode("utf-8", "replace")
        return out

    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path == "/ws":
            return self._ws(parse_qs(u.query).get("clientId", [""])[0])
        if u.path == "/system_stats":
            return self._json({"system": {"os": "linux", "ram_total": 16e9, "ram_free": 9e9, "comfyui_version": "fake"},
                               "devices": [{"name": "cuda:0 Fake GPU", "type": "cuda", "vram_total": 8e9,
                                            "vram_free": 5.5e9}]})
        if u.path == "/object_info":
            return self._json(OBJECT_INFO)
        if u.path == "/internal/folder_paths":
            base = Path(os.environ.get("FAKE_COMFY_MODELS") or (HERE / "_fake_models"))
            return self._json({k: [str(base / k)] for k in
                               ("checkpoints", "diffusion_models", "text_encoders", "vae", "loras")})
        if u.path.startswith("/history/"):
            pid = u.path.rsplit("/", 1)[1]
            h = S.history.get(pid)
            return self._json({pid: h} if h else {})
        if u.path == "/view":
            data = png()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if u.path == "/fake/prompts":
            return self._json(S.prompts)
        if u.path == "/fake/uploads":
            return self._json(S.uploads)
        return self._json({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        u = urlparse(self.path)
        body = self._body()
        if u.path == "/prompt":
            graph = body.get("prompt") or {}
            S.prompts.append(graph)
            errs = validate(graph)
            if errs:
                return self._json({"error": {"type": "prompt_outputs_failed_validation",
                                             "message": "Prompt outputs failed validation", "details": ""},
                                   "node_errors": errs}, 400)
            pid = uuid.uuid4().hex
            threading.Thread(target=run_job, args=(pid, graph, body.get("client_id", "")), daemon=True).start()
            return self._json({"prompt_id": pid, "number": len(S.prompts), "node_errors": {}})
        if u.path == "/interrupt":
            pid = body.get("prompt_id")
            S.interrupted.add(pid or "*")
            return self._json({})
        if u.path == "/upload/image":
            f = body.get("image") or {}
            if not isinstance(f, dict) or not f.get("data", b"").startswith(b"\x89PNG"):
                return self._json({"error": "not a picture"}, 400)
            rec = {"name": f["filename"], "subfolder": body.get("subfolder", ""), "type": body.get("type", "input"),
                   "size": len(f["data"]), "overwrite": body.get("overwrite", "")}
            with S.lock:
                S.uploads.append(rec)
            return self._json({"name": rec["name"], "subfolder": rec["subfolder"], "type": rec["type"]})
        if u.path in ("/queue", "/free"):
            return self._json({})
        return self._json({"error": "not found"}, 404)

    def _ws(self, cid: str):
        key = self.headers.get("Sec-WebSocket-Key", "")
        acc = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", acc)
        self.end_headers()
        q: queue.Queue = queue.Queue()
        S.clients[cid] = q
        q.put(json.dumps({"type": "status", "data": {"status": {"exec_info": {"queue_remaining": 0}}, "sid": cid}}))
        q.put(b"\x00\x00\x00\x01binary-preview")          # a binary frame the client must skip
        try:
            while True:
                try:
                    msg = q.get(timeout=0.5)
                except queue.Empty:
                    continue
                data = msg.encode() if isinstance(msg, str) else msg
                op = 0x1 if isinstance(msg, str) else 0x2
                n = len(data)
                hdr = struct.pack("!BB", 0x80 | op, n) if n < 126 else struct.pack("!BBH", 0x80 | op, 126, n) \
                    if n < 65536 else struct.pack("!BBQ", 0x80 | op, 127, n)
                self.wfile.write(hdr + data)
                self.wfile.flush()
        except OSError:
            pass
        finally:
            S.clients.pop(cid, None)
        self.close_connection = True


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if os.environ.get("FAKE_COMFY_ARGS"):
        Path(os.environ["FAKE_COMFY_ARGS"]).write_text(json.dumps({"argv": sys.argv, "cwd": os.getcwd(),
                                                                   "pid": os.getpid()}))
    if S.mode == "crash":
        print("Traceback (most recent call last):\n  File \"main.py\", line 1\nModuleNotFoundError: No module named 'torch'",
              flush=True)
        return 1
    port = int(argv[argv.index("--port") + 1]) if "--port" in argv else 8188
    host = "127.0.0.1"
    if S.mode == "slowstart":
        time.sleep(3)
    srv = ThreadingHTTPServer((host, port), H)
    srv.daemon_threads = True
    print(f"To see the GUI go to: http://{host}:{port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def make_fake_root(folder: Path, with_venv: bool = True, with_torch: bool = True) -> Path:
    """A folder that looks like ComfyUI (main.py, comfy/, nodes.py) whose main.py runs this fake."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "comfy").mkdir(exist_ok=True)
    (folder / "nodes.py").write_text("# fake\n")
    (folder / "main.py").write_text(f"import sys; sys.path.insert(0, {str(HERE)!r})\nimport fake_comfy\n"
                                    "raise SystemExit(fake_comfy.main())\n")
    if with_venv:
        b = folder / "venv" / ("Scripts" if sys.platform == "win32" else "bin")
        b.mkdir(parents=True, exist_ok=True)
        py = b / ("python.exe" if sys.platform == "win32" else "python")
        if not py.exists():
            try:
                py.symlink_to(sys.executable)
            except OSError:
                import shutil
                shutil.copy2(sys.executable, py)
        base = Path(getattr(sys, "_base_executable", sys.executable)).parent
        (folder / "venv" / "pyvenv.cfg").write_text(f"home = {base}\ninclude-system-site-packages = false\n")
        if with_torch:      # a stub 'torch' so Swale's quick PyTorch check passes
            sp = (folder / "venv" / "Lib" / "site-packages") if sys.platform == "win32" else \
                (folder / "venv" / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages")
            (sp / "torch").mkdir(parents=True, exist_ok=True)
            (sp / "torch" / "__init__.py").write_text(
                "__version__ = '2.99.0+fake'\nclass cuda:\n    @staticmethod\n    def is_available(): return False\n"
                "class version:\n    hip = None\n")
    return folder


if __name__ == "__main__":
    raise SystemExit(main())
