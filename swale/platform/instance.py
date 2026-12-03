"""One Swale at a time.

Two Swales used to share (and overwrite) the same settings.json and queue.json and could
download the same queue rows twice. Now the first Swale holds a lock file in Swale's config
folder; a second start just asks the running one to come to the front (and open the tab it
was asked for) and quits. A restart after an update passes ``--restarted`` and waits for the
old Swale to finish closing instead of giving up.

The lock is a QLockFile: a Swale that crashed or was killed leaves a stale lock that is
detected by its process id and taken over. SWALE_ALLOW_MULTIPLE=1 switches this off.
"""
from __future__ import annotations

import hashlib
import os

from PySide6.QtCore import QLockFile, QObject, Signal

from swale import APP_ID
from swale.paths import config_dir


def server_name() -> str:
    h = hashlib.sha1(str(config_dir()).encode("utf-8", "replace")).hexdigest()[:12]
    return f"{APP_ID}-{h}"


class SingleInstance(QObject):
    message = Signal(str)          # "show" or "tab:<name>" from a second start

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lock = QLockFile(str(config_dir() / f"{APP_ID}.lock"))
        self.lock.setStaleLockTime(0)          # stale = its process is gone (checked by pid)
        self.server = None

    def acquire(self, wait_ms: int = 0) -> bool:
        if os.environ.get("SWALE_ALLOW_MULTIPLE"):
            return True
        if self.lock.tryLock(max(0, int(wait_ms))):
            return True
        self.lock.removeStaleLockFile()
        return self.lock.tryLock(0)

    def release(self) -> None:
        try:
            self.lock.unlock()
        except Exception:  # noqa: BLE001
            pass

    def listen(self) -> bool:
        try:
            from PySide6.QtNetwork import QLocalServer
        except ImportError:
            return False
        name = server_name()
        QLocalServer.removeServer(name)        # a leftover socket from a crashed Swale (Linux)
        srv = QLocalServer(self)
        if not srv.listen(name):
            return False
        srv.newConnection.connect(lambda: self._accept(srv))
        self.server = srv
        return True

    def _accept(self, srv) -> None:
        while srv.hasPendingConnections():
            c = srv.nextPendingConnection()
            if c is None:
                return

            def read(c=c):
                data = bytes(c.readAll()).decode("utf-8", "replace").strip()
                for line in data.splitlines() or ["show"]:
                    self.message.emit(line.strip() or "show")
                c.disconnectFromServer()
            if c.waitForReadyRead(1000):
                read()
            else:
                c.readyRead.connect(read)


def tell_running(message: str = "show", timeout_ms: int = 1500) -> bool:
    """Ask the Swale that is already open to come to the front. True when it answered."""
    try:
        from PySide6.QtNetwork import QLocalSocket
    except ImportError:
        return False
    s = QLocalSocket()
    s.connectToServer(server_name())
    if not s.waitForConnected(timeout_ms):
        return False
    s.write((message + "\n").encode("utf-8"))
    s.flush()
    s.waitForBytesWritten(timeout_ms)
    s.disconnectFromServer()
    return True
