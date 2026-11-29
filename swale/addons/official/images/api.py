"""ComfyUI's HTTP + websocket API, with nothing but the standard library.

    c = ComfyClient("127.0.0.1", 8188)
    c.object_info()                      # every node ComfyUI knows, with its file lists
    pid = c.queue_prompt(graph)          # -> prompt id
    for ev in c.events():  ...           # progress / executing / executed / execution_error

Swale only ever talks to a ComfyUI on this computer (127.0.0.1), so there is no TLS here.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Iterator


class ComfyError(RuntimeError):
    """A request ComfyUI refused or couldn't answer; ``data`` holds its JSON reply, if any."""

    def __init__(self, msg: str, data: dict | None = None, status: int = 0):
        super().__init__(msg)
        self.data = data or {}
        self.status = status


class ComfyClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 8188, client_id: str | None = None):
        self.host, self.port = host, int(port)
        self.client_id = client_id or uuid.uuid4().hex
        self._ws: _WebSocket | None = None

    @property
    def base(self) -> str:
        return f"http://{self.host}:{self.port}"

    # ---- HTTP -------------------------------------------------------------------------------
    def _req(self, path: str, data=None, timeout: float = 30.0, raw: bool = False):
        body = None
        headers = {"User-Agent": "Swale-AI-Images"}
        if data is not None:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=body, headers=headers,
                                     method="POST" if data is not None else "GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never via a proxy
        try:
            with opener.open(req, timeout=timeout) as r:
                payload = r.read()
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            try:
                js = json.loads(txt)
            except ValueError:
                js = {"error": {"message": txt[:400]}}
            raise ComfyError(f"ComfyUI answered {e.code}", js, e.code) from None
        except (urllib.error.URLError, OSError) as e:
            raise ComfyError(f"Can't reach ComfyUI at {self.base} ({getattr(e, 'reason', e)})") from None
        if raw:
            return payload
        if not payload:
            return {}
        try:
            return json.loads(payload.decode("utf-8"))
        except ValueError:
            return {}

    def alive(self, timeout: float = 2.0) -> bool:
        try:
            return "system" in self.system_stats(timeout)
        except ComfyError:
            return False

    def system_stats(self, timeout: float = 5.0) -> dict:
        return self._req("/system_stats", timeout=timeout)

    def object_info(self, timeout: float = 60.0) -> dict:
        return self._req("/object_info", timeout=timeout)

    def folder_paths(self) -> dict:
        """{folder: [dirs…]} - where ComfyUI looks for each kind of model (newer ComfyUI only)."""
        try:
            data = self._req("/internal/folder_paths", timeout=10)
        except ComfyError:
            return {}
        out = {}
        for k, v in (data or {}).items():
            dirs = [p[0] if isinstance(p, (list, tuple)) else p for p in (v or [])]
            out[k] = [d for d in dirs if isinstance(d, str)]
        return out

    def queue_prompt(self, graph: dict) -> str:
        r = self._req("/prompt", {"prompt": graph, "client_id": self.client_id})
        if r.get("node_errors"):
            raise ComfyError("ComfyUI refused the job", r, 400)
        pid = r.get("prompt_id")
        if not pid:
            raise ComfyError("ComfyUI didn't accept the job", r)
        return pid

    def upload_image(self, data: bytes, name: str, subfolder: str = "swale") -> str:
        """Put a picture (PNG bytes) in ComfyUI's input folder; returns the name LoadImage wants
        ("subfolder/name"). Same name = replaced, so a re-used picture isn't stored twice."""
        boundary = "----swale" + uuid.uuid4().hex
        parts = []
        for k, v in (("overwrite", "true"), ("type", "input"), ("subfolder", subfolder)):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
                     f"Content-Type: image/png\r\n\r\n".encode() + data + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(self.base + "/upload/image", data=b"".join(parts), method="POST",
                                     headers={"User-Agent": "Swale-AI-Images",
                                              "Content-Type": f"multipart/form-data; boundary={boundary}"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=60) as r:
                js = json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            raise ComfyError(f"ComfyUI didn't take the picture (answered {e.code})", {}, e.code) from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ComfyError(f"Couldn't send the picture to ComfyUI ({getattr(e, 'reason', e)})") from None
        n, sub = js.get("name") or name, js.get("subfolder", subfolder)
        return f"{sub}/{n}" if sub else n

    def interrupt(self, prompt_id: str | None = None) -> None:
        self._req("/interrupt", {"prompt_id": prompt_id} if prompt_id else {}, timeout=5)

    def delete_queued(self, ids: list[str]) -> None:
        if ids:
            self._req("/queue", {"delete": list(ids)}, timeout=5)

    def history(self, prompt_id: str) -> dict:
        return self._req("/history/" + urllib.parse.quote(prompt_id), timeout=15).get(prompt_id, {})

    def view(self, filename: str, subfolder: str = "", type_: str = "output") -> bytes:
        q = urllib.parse.urlencode({"filename": filename, "subfolder": subfolder, "type": type_})
        return self._req("/view?" + q, timeout=60, raw=True)

    def free_memory(self) -> None:
        try:
            self._req("/free", {"unload_models": True, "free_memory": True}, timeout=10)
        except ComfyError:
            pass

    # ---- websocket --------------------------------------------------------------------------
    def connect(self, timeout: float = 10.0) -> None:
        self.close()
        self._ws = _WebSocket(self.host, self.port, f"/ws?clientId={self.client_id}", timeout)

    def close(self) -> None:
        if self._ws:
            self._ws.close()
        self._ws = None

    def events(self, poll: float = 0.5) -> Iterator[dict | None]:
        """Yield websocket JSON messages; yields None every ``poll`` seconds when idle (so the
        caller can check for Cancel). Binary preview frames are skipped."""
        if not self._ws:
            self.connect()
        ws = self._ws
        while ws and not ws.closed:
            msg = ws.recv(poll)
            if msg is None:
                yield None
                continue
            if isinstance(msg, str):
                try:
                    yield json.loads(msg)
                except ValueError:
                    continue
        raise ComfyError("The connection to ComfyUI was closed (did it stop or crash?)")


class _WebSocket:
    """Just enough RFC 6455 for ComfyUI's /ws feed: text + binary frames, ping/pong, close."""

    def __init__(self, host: str, port: int, path: str, timeout: float = 10.0):
        self.closed = False
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: Swale-AI-Images\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ComfyError("ComfyUI closed the websocket handshake")
            buf += chunk
        head, self._buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ComfyError("ComfyUI refused the websocket: " + head.split(b"\r\n", 1)[0].decode("latin-1"))
        self._frag: list[bytes] = []
        self._frag_op = 0

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                self.closed = True
                raise ConnectionError("closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send(self, op: int, payload: bytes = b"") -> None:
        mask = os.urandom(4)
        n = len(payload)
        if n < 126:
            hdr = struct.pack("!BB", 0x80 | op, 0x80 | n)
        elif n < 65536:
            hdr = struct.pack("!BBH", 0x80 | op, 0x80 | 126, n)
        else:
            hdr = struct.pack("!BBQ", 0x80 | op, 0x80 | 127, n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(hdr + mask + masked)

    def recv(self, timeout: float):
        """One message (str or bytes), or None when nothing arrived within ``timeout``."""
        if self.closed:
            return None
        self.sock.settimeout(timeout)
        try:
            while True:
                if not self._buf:
                    try:
                        chunk = self.sock.recv(65536)
                    except (socket.timeout, TimeoutError):
                        return None
                    if not chunk:
                        self.closed = True
                        return None
                    self._buf += chunk
                self.sock.settimeout(30)          # the rest of a started frame comes quickly
                b1, b2 = self._read(2)
                fin, op = b1 & 0x80, b1 & 0x0F
                n = b2 & 0x7F
                if n == 126:
                    n = struct.unpack("!H", self._read(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", self._read(8))[0]
                mask = self._read(4) if b2 & 0x80 else b""
                data = self._read(n)
                if mask:
                    data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                self.sock.settimeout(timeout)
                if op == 0x8:
                    self.closed = True
                    return None
                if op == 0x9:
                    self._send(0xA, data)
                    continue
                if op == 0xA:
                    continue
                if op in (0x1, 0x2):
                    self._frag, self._frag_op = [data], op
                elif op == 0x0:
                    self._frag.append(data)
                if not fin:
                    continue
                whole = b"".join(self._frag)
                self._frag = []
                return whole.decode("utf-8", "replace") if self._frag_op == 0x1 else whole
        except (ConnectionError, OSError, struct.error):
            self.closed = True
            return None

    def close(self) -> None:
        if not self.closed:
            try:
                self._send(0x8, b"")
            except OSError:
                pass
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=0.5):
            return True
    except OSError:
        return False


def free_port(start: int = 8188, host: str = "127.0.0.1") -> int:
    for p in range(int(start), int(start) + 200):
        if port_in_use(p, host):
            continue
        s = socket.socket()
        try:
            s.bind((host, p))
            return p
        except OSError:
            continue
        finally:
            s.close()
    raise RuntimeError("No free network port for the image engine")
