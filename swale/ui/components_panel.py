"""Settings > Components & updates: one table for Swale, yt-dlp, deno, ffmpeg and add-ons.

Check all -> newest versions with per-item and total download sizes; Update (selected or all)
backs each component up, installs, self-checks and rolls back by itself when the check fails;
Roll back restores the previous copy by hand.
"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QLabel, QMessageBox, QProgressBar,
                               QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from swale.core import components as comp
from swale.ui.cards import FlowLayout
from swale.ui.widgets import muted

STATUS_TEXT = {"update": "Update available", "repair": "Needs repair", "current": "Up to date",
               "unpublished": "Not published yet", "error": "Check failed", "unavailable": "—",
               "unknown": "Not checked"}


class ComponentsPanel(QWidget):
    changed = Signal(str)                  # component id that was updated / rolled back
    _sig = Signal(str, object)             # (kind, payload) from worker threads

    def __init__(self, components: list[comp.Component] | None = None, parent=None, synchronous: bool = False):
        super().__init__(parent)
        self.components = components if components is not None else comp.all_components()
        self.synchronous = synchronous     # tests: run work on the calling thread
        self.alerts: list[str] = []
        # pop-up when an update failed its test and was rolled back (tests swap this out)
        self.alert = lambda text: QMessageBox.warning(self, "Update rolled back", text +
                                                      "\n\nYou're still on the version that worked.")
        self.results: dict[str, comp.CheckResult] = {}
        self.currents: dict[str, tuple] = {}
        self.busy = False
        self._build()
        self._sig.connect(self._on_sig)
        self.refresh_rows()
        self.probe_versions()

    def probe_versions(self) -> None:
        """Read the versions in use (runs each tool once) off the UI thread."""
        def work():
            out = {}
            for c in self.components:
                try:
                    out[c.id] = c.current()
                except Exception as e:  # noqa: BLE001
                    out[c.id] = (None, f"error: {e}")
            self._sig.emit("currents", out)
        if self.synchronous:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()

    # ---- UI ------------------------------------------------------------------
    def _build(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Component", "In use", "Newest", "Download", "Status"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setMinimumHeight(220)
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        for i in (1, 2, 3):
            h.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(4, QHeaderView.Stretch)
        lay.addWidget(self.tree)
        row = FlowLayout()
        self.btn_check = QPushButton("Check all")
        self.btn_update = QPushButton("Update selected")
        self.btn_update_all = QPushButton("Update all")
        self.btn_rollback = QPushButton("Roll back selected")
        for b in (self.btn_check, self.btn_update, self.btn_update_all, self.btn_rollback):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.total = QLabel("")
        lay.addWidget(self.total)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        lay.addWidget(self.progress)
        self.info = muted("")
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.info)
        lay.addWidget(muted("Every update is backed up first and checked after installing; if the new copy "
                            "doesn't work, Swale puts the old one back by itself. System copies (pacman, the "
                            "Windows package) are never changed - Swale's own copies simply take priority."))
        self.btn_check.clicked.connect(self.check_all)
        self.btn_update.clicked.connect(lambda: self.update_items(self.selected()))
        self.btn_update_all.clicked.connect(lambda: self.update_items(self.updatable()))
        self.btn_rollback.clicked.connect(lambda: self.rollback_items(self.selected()))
        self.tree.itemSelectionChanged.connect(self._sync_buttons)

    def _comp(self, cid: str) -> comp.Component:
        return next(c for c in self.components if c.id == cid)

    def selected(self) -> list[str]:
        return [it.data(0, Qt.UserRole) for it in self.tree.selectedItems()]

    def updatable(self) -> list[str]:
        return [c.id for c in self.components if c.can_install
                and self.results.get(c.id) and self.results[c.id].status in ("update", "repair")]

    def refresh_rows(self) -> None:
        sel = set(self.selected())
        self.tree.clear()
        for c in self.components:
            ver, origin = self.currents.get(c.id, ("…", ""))
            r = self.results.get(c.id)
            status = STATUS_TEXT.get(r.status, r.status) if r else STATUS_TEXT["unknown"]
            if r and r.status == "update" and not c.can_install:
                status = "Update available (see below)"
            it = QTreeWidgetItem([c.name, (ver or "not installed") + (f"  ({origin})" if origin else ""),
                                  (r.latest or "—") if r else "", comp.human_size(r.size) if r and
                                  r.status in ("update", "repair") else "", status])
            it.setData(0, Qt.UserRole, c.id)
            it.setToolTip(0, c.description)
            if r and r.message:
                it.setToolTip(4, r.message)
            self.tree.addTopLevelItem(it)
            if c.id in sel:
                it.setSelected(True)
        todo = [self.results[i] for i in self.updatable()]
        if self.results:
            n = len(todo)
            self.total.setText(f"<b>{n} update{'s' if n != 1 else ''}</b> · total download "
                               f"{comp.human_size(comp.total_size(todo))}" if n else "Everything is up to date.")
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        idle = not self.busy
        sel = self.selected()
        self.btn_check.setEnabled(idle)
        self.btn_update.setEnabled(idle and any(i in self.updatable() for i in sel))
        n = len(self.updatable())
        self.btn_update_all.setEnabled(idle and n > 0)
        size = comp.total_size([self.results[i] for i in self.updatable()])
        self.btn_update_all.setText(f"Update all ({comp.human_size(size)})" if n else "Update all")
        self.btn_rollback.setEnabled(idle and any(self._comp(i).has_backup() for i in sel))

    # ---- work ---------------------------------------------------------------
    def _run(self, fn) -> None:
        self.busy = True
        self._sync_buttons()

        def guarded():
            # whatever goes wrong, the panel must come back (it used to stay "busy" for good,
            # with every button greyed out, when a job raised before its "done")
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                self._sig.emit("done", f"Something went wrong: {e}")
        if self.synchronous:
            guarded()
        else:
            threading.Thread(target=guarded, daemon=True).start()

    def check_all(self) -> None:
        self.info.setText("Checking…")

        def work():
            for c in self.components:
                try:
                    r = c.check()
                except Exception as e:  # noqa: BLE001
                    r = comp.CheckResult(status="error", message=str(e))
                self._sig.emit("result", (c.id, r))
            self._sig.emit("done", "")
        self._run(work)

    def update_items(self, ids: list[str]) -> None:
        ids = [i for i in ids if i in self.updatable()]
        if not ids:
            return
        self.progress.setValue(0)
        self.progress.show()

        def work():
            msgs = []
            for i in ids:
                c = self._comp(i)
                self._sig.emit("info", f"Updating {c.name}…")
                try:
                    msgs.append(c.update(progress=lambda p: self._sig.emit("progress", p),
                                         log=lambda m: self._sig.emit("log", m), res=self.results.get(i)))
                    self._sig.emit("result", (i, c.last or comp.CheckResult(status="current")))
                    self._sig.emit("changed", i)
                except Exception as e:  # noqa: BLE001
                    msgs.append(str(e))
                    if "rolled back" in str(e) or "removed it again" in str(e):
                        self._sig.emit("alert", str(e))      # tell the user, not just a status line
                    self._sig.emit("changed", i)
            self._sig.emit("done", "\n".join(msgs))
        self._run(work)

    def rollback_items(self, ids: list[str]) -> None:
        def work():
            msgs = []
            for i in ids:
                c = self._comp(i)
                hint = getattr(c, "rollback_hint", lambda: "")()
                try:
                    if c.has_backup():
                        msgs.append(c.rollback())
                        self.results.pop(i, None)
                        self._sig.emit("changed", i)
                    elif hint:
                        msgs.append(hint)
                except Exception as e:  # noqa: BLE001
                    msgs.append(str(e))
            self._sig.emit("done", "\n".join(msgs))
        self._run(work)

    def _on_sig(self, kind: str, payload) -> None:
        if kind == "currents":
            self.currents.update(payload)
            self.refresh_rows()
        elif kind == "result":
            cid, r = payload
            self.results[cid] = r
            self.refresh_rows()
        elif kind == "progress":
            self.progress.setValue(int(payload))
        elif kind == "info":
            self.info.setText(payload)
        elif kind == "changed":
            self.changed.emit(payload)
        elif kind == "alert":
            self.alerts.append(payload)
            if self.alert:
                self.alert(payload)
        elif kind == "done":
            self.busy = False
            self.progress.hide()
            msgs = payload or ""
            extra = [r.message for cid, r in self.results.items()
                     if r.status == "update" and not self._comp(cid).can_install and r.message]
            self.info.setText("\n".join(x for x in [msgs, *extra] if x) or "")
            self.refresh_rows()
            self.probe_versions()
