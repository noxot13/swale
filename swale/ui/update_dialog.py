"""Check for Updates dialog."""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar,
                               QPushButton, QVBoxLayout)

from swale import __version__
from swale.core import app_update as au
from swale.ui.widgets import muted, primary

METHOD_LABELS = {"aur": "AUR package", "appimage": "AppImage", "windows": "Windows installer",
                 "source": "installed from source"}


class _Bridge(QObject):
    checked = Signal(object)
    progress = Signal(int)
    done = Signal(bool, str)


class UpdateDialog(QDialog):
    def __init__(self, parent=None, checker=au.check_for_update):
        super().__init__(parent)
        self.setWindowTitle("Check for updates")
        self.setMinimumWidth(520)
        self.info: au.UpdateInfo | None = None
        self.method = au.install_method()
        self.b = _Bridge()
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        self.head = QLabel("Checking for updates…")
        self.head.setStyleSheet("font-weight:600; font-size:12pt;")
        self.head.setWordWrap(True)
        lay.addWidget(self.head)
        self.sub = muted(f"Swale {__version__} · {METHOD_LABELS.get(self.method, self.method)}")
        self.sub.setWordWrap(True)
        lay.addWidget(self.sub)
        self.cmd = QLineEdit()
        self.cmd.setReadOnly(True)
        self.cmd.hide()
        lay.addWidget(self.cmd)
        self.note = muted("")
        self.note.setWordWrap(True)
        self.note.hide()
        lay.addWidget(self.note)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.hide()
        lay.addWidget(self.bar)
        row = QHBoxLayout()
        self.btn_copy = QPushButton("Copy command")
        self.btn_term = primary("Run update in terminal")
        self.btn_update = primary("Download && install")
        self.btn_full = QPushButton("Full download instead")
        self.btn_full.setToolTip("Download the whole new AppImage / installer instead of the small update")
        self.btn_page = QPushButton("Release notes")
        self.btn_close = QPushButton("Close")
        self.use_core = False
        for w in (self.btn_copy, self.btn_term, self.btn_update, self.btn_full, self.btn_page):
            w.hide()
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.btn_close.clicked.connect(self.accept)
        self.btn_copy.clicked.connect(self._copy)
        self.btn_term.clicked.connect(self._terminal)
        self.btn_update.clicked.connect(self._download)
        self.btn_full.clicked.connect(self._download_full)
        self.btn_page.clicked.connect(lambda: self.info and QDesktopServices.openUrl(QUrl(self.info.url)))
        self.b.checked.connect(self._on_checked)
        self.b.progress.connect(self.bar.setValue)
        self.b.done.connect(self._on_done)
        def check():
            # the dialog used to sit on "Checking…" for good when the check itself raised
            try:
                info = checker()
            except Exception as e:  # noqa: BLE001
                info = au.UpdateInfo("error", f"The update check failed ({e}). Try again later.")
            self.b.checked.emit(info)
        threading.Thread(target=check, daemon=True).start()

    # Wrapped labels don't grow a dialog on their own: give each one the height its text
    # needs at the current width, then let the dialog resize (fixes clipped text).
    def _wrapped(self) -> list[QLabel]:
        return [w for w in (self.head, self.sub, self.note) if w.wordWrap()]

    def fit_text(self) -> None:
        lay = self.layout()
        m = lay.contentsMargins()
        width = max(self.width(), self.minimumWidth()) - m.left() - m.right()
        for lbl in self._wrapped():
            lbl.setMinimumHeight(lbl.heightForWidth(width) if lbl.isVisibleTo(self) and lbl.text() else 0)
        lay.activate()
        self.resize(self.width(), max(self.height(), self.sizeHint().height()))

    def resizeEvent(self, e) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(e)
        if getattr(self, "_fitting", False):
            return
        self._fitting = True
        try:
            m = self.layout().contentsMargins()
            width = self.width() - m.left() - m.right()
            for lbl in self._wrapped():
                if lbl.isVisibleTo(self) and lbl.text():
                    lbl.setMinimumHeight(lbl.heightForWidth(width))
        finally:
            self._fitting = False

    def _set_note(self, text: str) -> None:
        self.note.setText(text)
        self.note.show()
        self.fit_text()

    def _on_checked(self, info: au.UpdateInfo) -> None:
        self.info = info
        self.head.setText(info.message)
        self.fit_text()
        if info.status != "update":
            return
        self.btn_page.setVisible(bool(info.url))
        if self.method == "aur":
            self.cmd.setText(au.aur_update_command())
            self.cmd.show()
            self.btn_copy.show()
            self.btn_term.show()
            self._set_note("The terminal will ask for your password - Swale never sees it.")
        elif self.method in ("appimage", "windows"):
            if info.core_asset:
                from swale.core.components import human_size
                self.use_core = True
                self.btn_update.setText(f"Download && install ({human_size(info.core_size)})")
                self.btn_full.show()
                self._set_note("Small update: only Swale's own code is downloaded - Python, Qt and the "
                               "bundled tools you already have stay as they are. Restart Swale afterwards.")
            self.btn_update.show()
        else:
            self.cmd.setText(au.source_hint())
            self.cmd.show()
            self.btn_copy.show()

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.cmd.text())
        self._set_note("Copied to the clipboard.")

    def _terminal(self) -> None:
        try:
            term = au.run_in_terminal(self.cmd.text())
            self._set_note(f"Opened {term}. Restart Swale when the update finishes.")
        except Exception as e:  # noqa: BLE001
            self._set_note(str(e))

    def _download_full(self) -> None:
        self.use_core = False
        self.btn_full.hide()
        self.btn_update.setText("Download && install")
        self._download()

    def _download(self) -> None:
        self.btn_update.setEnabled(False)
        self.btn_full.setEnabled(False)
        self.bar.show()

        def work():
            try:
                if self.use_core:
                    self.b.done.emit(True, "core:" + au.update_core(self.info, self.b.progress.emit))
                elif self.method == "appimage":
                    path = au.update_appimage(self.info, self.b.progress.emit)
                    self.b.done.emit(True, str(path))
                else:
                    path = au.update_windows(self.info, self.b.progress.emit)
                    self.b.done.emit(True, str(path))
            except Exception as e:  # noqa: BLE001
                self.b.done.emit(False, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _on_done(self, ok: bool, msg: str) -> None:
        self.btn_update.setEnabled(True)
        self.btn_full.setEnabled(True)
        if not ok:
            self._set_note("⚠ " + msg + (" You can try the full download instead." if self.use_core else ""))
            return
        if msg.startswith("core:"):
            from swale.core import core_update
            r = QMessageBox.question(self, "Update installed",
                                     f"Swale {msg[5:]} is installed. Restart Swale now to use it?")
            if r == QMessageBox.Yes:
                core_update.restart()
                QGuiApplication.quit()
            else:
                self._set_note(f"Swale {msg[5:]} starts the next time you open Swale.")
            return
        if self.method == "appimage":
            r = QMessageBox.question(self, "Update installed", "Swale was updated. Restart now?")
            if r == QMessageBox.Yes:
                au.restart_appimage(msg)
                QGuiApplication.quit()
        else:
            self._set_note("The installer has started. Swale will close so it can be updated.")
            QGuiApplication.quit()
