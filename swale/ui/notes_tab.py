"""Notes tab: a big "Open notes" button (the full manual opens in your browser) + quick tips.

The manual itself is built from Markdown topics by swale.core.manual - see swale/notes/*.md.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from swale import __version__
from swale.core import manual
from swale.ui.widgets import card, h1, muted

TIPS = [
    ("Download again", "A link you add by hand always downloads - finished rows have a "
                       "<b>Download again</b> button (right-click for more). Nothing is ever overwritten.",
     "download-again"),
    ("Clear all", "Stops what's running and empties the queue. Finished files are never deleted.", "queue"),
    ("Recording ads", "The Recorder captures ads too - use an ad blocker like uBlock Origin in your browser, "
                      "or the Downloader for YouTube.", "ads"),
    ("YouTube acting up?", "Update yt-dlp in <b>Settings → Components &amp; updates</b>.", "downloader-tips"),
    ("Updates", "Every update is tested and rolls itself back if the test fails. The AppImage and Windows "
                "versions download just Swale's own code when that's all that changed.",
     "core-updates"),
]


def notes_html(platform: str | None = None) -> str:
    """All of the manual's text as plain HTML for this OS (kept for older callers and tests)."""
    return manual.body_html(platform or sys.platform, addon_dirs=_all_addon_dirs())


def _all_addon_dirs() -> list:
    """Every official add-on's pages, installed or not (for the plain-text view)."""
    try:
        from swale.addons.official import official_addons
        return [(a.name, a.notes_dir()) for a in official_addons() if a.notes_dir()]
    except Exception:  # noqa: BLE001
        return []


def __getattr__(name: str):             # NOTES: the Linux manual text, built on first use
    if name == "NOTES":
        return notes_html("linux")
    raise AttributeError(name)


class NotesTab(QWidget):
    title = "Notes"
    icon = "help-about"

    BASE_PT = 10.5
    ZOOM_MIN, ZOOM_MAX = -4, 14

    def __init__(self, settings=None, status=None, parent=None, addons=None, opener=None):
        super().__init__(parent)
        self.s = settings
        self.status = status
        self.addons = addons             # callable -> add-on objects whose pages to include
        self.opener = opener             # tests replace the browser
        self.last_path = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 14)
        lay.setSpacing(12)
        lay.addWidget(h1("Notes"))
        lay.addWidget(muted(f"Swale {__version__} - the full manual opens in your web browser. It's a file on "
                            "your computer, so it works offline, with search and links to every section."))
        row = QHBoxLayout()
        self.btn_open = QPushButton("Open notes")
        self.btn_open.setObjectName("bigbutton")
        self.btn_open.setMinimumHeight(56)
        self.btn_open.setMinimumWidth(260)
        self.btn_open.setCursor(Qt.PointingHandCursor)
        self.btn_open.clicked.connect(lambda: self.open_notes())
        row.addWidget(self.btn_open)
        row.addStretch(1)
        lay.addLayout(row)
        self.state = muted("")
        lay.addWidget(self.state)

        c, cl = card()
        self.tips_title = QLabel("<b>Quick tips</b>")
        cl.addWidget(self.tips_title)
        self.tip_labels = []
        for head, text, anchor in TIPS:
            lbl = QLabel(f"<b>{head}</b> - {text} <a href='#{anchor}'>More…</a>")
            lbl.setWordWrap(True)
            lbl.setTextFormat(Qt.RichText)
            lbl.linkActivated.connect(lambda href: self.open_notes(href.lstrip("#")))
            cl.addWidget(lbl)
            self.tip_labels.append(lbl)
        lay.addWidget(c)
        self.zoom_hint = muted("Ctrl + mouse wheel or Ctrl +/- zooms the tips, Ctrl+0 resets.")
        lay.addWidget(self.zoom_hint)
        lay.addStretch(1)
        # the quick tips zoom like the old Notes page did: Ctrl+wheel, Ctrl +/-, Ctrl+0
        for keys, step in (("Ctrl++", 1), ("Ctrl+=", 1), ("Ctrl+-", -1), ("Ctrl+0", 0)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(Qt.WidgetWithChildrenShortcut)
            sc.activated.connect(lambda st=step: self.set_zoom(0 if st == 0 else self.zoom + st))
        self.zoom = 0
        try:
            self.set_zoom(int(self.s.get("notes_zoom", 0) or 0) if self.s is not None else 0, save=False)
        except (TypeError, ValueError):
            self.set_zoom(0, save=False)

    # ---- zoom (quick tips) --------------------------------------------------------------
    def set_zoom(self, steps: int, save: bool = True) -> None:
        self.zoom = max(self.ZOOM_MIN, min(self.ZOOM_MAX, int(steps)))
        pt = self.BASE_PT + self.zoom
        for lbl in (self.tips_title, *self.tip_labels):
            lbl.setStyleSheet(f"font-size: {pt:.1f}pt;")
        if save and self.s is not None:
            self.s.set("notes_zoom", self.zoom)

    def wheelEvent(self, e) -> None:
        if e.modifiers() & Qt.ControlModifier:
            dy = e.angleDelta().y()
            if dy:
                self.set_zoom(self.zoom + (1 if dy > 0 else -1))
            e.accept()
            return
        super().wheelEvent(e)

    def _addon_objects(self):
        try:
            return self.addons() if callable(self.addons) else self.addons
        except Exception:  # noqa: BLE001
            return None

    def open_notes(self, anchor: str = ""):
        try:
            path = manual.open_manual(anchor, opener=self.opener, addons=self._addon_objects())
        except Exception as e:  # noqa: BLE001
            self.state.setText(f"⚠ Couldn't open the notes: {e}")
            return None
        self.last_path = path
        self.state.setText(f"Opened in your browser: {path}")
        return path

    def shutdown(self) -> None:
        pass
