"""Downloader tab: URLs -> MP3 / video via the persistent queue."""
from __future__ import annotations


from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox,
                               QFrame, QHBoxLayout, QHeaderView, QLabel, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from swale.core import browser_login
from swale.core import queue_manager as qm
from swale.core.audio import fill_format_combo
from swale.core.error_parser import ACT_COOKIES, ACT_RECORDER, ACT_RESUME, ACT_UPDATE, FriendlyError
from swale.core.updater import resolve_ytdlp
from swale.theme import STATUS_COLORS
from swale.ui.cards import FlowLayout, Card, CardArea, Field, TabHeader
from swale.ui.widgets import Collapsible, FolderPicker, RawLog, muted, open_folder, primary

AUDIO_TOP = [("Original (no re-encode)", qm.ORIGINAL)]
VIDEO_Q = [("Best available", "best"), ("2160p (4K)", "2160p"), ("1440p", "1440p"), ("1080p", "1080p"),
           ("720p", "720p"), ("480p", "480p"), ("360p", "360p")]
CONTAINERS = [("MP4", "mp4"), ("MKV", "mkv"), ("WebM", "webm"), ("MOV", "mov"), ("Original (as served)", "original")]
FPS_Q = [("Any frame rate", ""), ("Max 60 fps", "60"), ("Max 30 fps", "30"), ("Max 24 fps", "24")]
BROWSERS = [("None", "none"), ("Firefox (Swale profile)", "firefox-swale"), ("Firefox", "firefox"),
            ("Chrome", "chrome"), ("Chromium", "chromium"), ("Edge", "edge"), ("Brave", "brave"),
            ("Opera", "opera"), ("Vivaldi", "vivaldi")]


class DownloaderTab(QWidget):
    title = "Downloader"
    icon = "folder-download"
    request_tab = Signal(str)
    request_ytdlp_update = Signal()

    def __init__(self, settings, status, parent=None):
        super().__init__(parent)
        self.s = settings
        self.status = status
        self.queue = qm.QueueManager(settings, self._ytdlp_path, self)
        self._rows: dict[str, QTreeWidgetItem] = {}
        self._yt_cache: tuple[str, str | None] | None = None
        # Confirmation hook for Clear all (tests replace it); returns True for "Yes".
        self.confirm = self._confirm_dialog
        self._build()
        self._wire()
        self._rebuild_rows()
        self._apply_mode()

    # ---- yt-dlp resolution (cached per source setting) ------------------
    def _ytdlp_path(self) -> str | None:
        src = self.s.get("ytdlp_source", "auto")
        if not self._yt_cache or self._yt_cache[0] != src:
            self._yt_cache = (src, resolve_ytdlp(src).path)
        return self._yt_cache[1]

    # ---- UI ---------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 14)
        root.setSpacing(12)
        self.header = TabHeader("Downloader", "Paste one or more links (videos or whole playlists), one per line.")
        root.addWidget(self.header)

        # Friendly error banner (full width, above the cards)
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        bl = QVBoxLayout(self.banner)
        self.b_title = QLabel()
        self.b_title.setStyleSheet("font-weight:600; font-size:11.5pt;")
        self.b_msg = QLabel()
        self.b_msg.setWordWrap(True)
        self.b_hint = QLabel()
        self.b_hint.setWordWrap(True)
        self.b_hint.setObjectName("muted")
        brow = QHBoxLayout()
        self.b_resume = QPushButton("Resume")
        self.b_update = QPushButton("Update yt-dlp")
        self.b_cookies = QPushButton("Browser cookies…")
        self.b_rec = QPushButton("Open Recorder")
        self.b_close = QPushButton("Dismiss")
        for b in (self.b_resume, self.b_update, self.b_cookies, self.b_rec):
            brow.addWidget(b)
        brow.addStretch(1)
        brow.addWidget(self.b_close)
        bl.addWidget(self.b_title)
        bl.addWidget(self.b_msg)
        bl.addWidget(self.b_hint)
        bl.addLayout(brow)
        self.banner.hide()
        root.addWidget(self.banner)

        self.area = CardArea("downloader", self.s)
        self.header.add_area(self.area)
        root.addWidget(self.area, 1)

        # ---- links card
        c = Card("links", "Links")
        self.links_card = c
        self.urls = QPlainTextEdit()
        self.urls.setPlaceholderText("https://www.youtube.com/watch?v=…\nhttps://www.youtube.com/playlist?list=…")
        self.urls.setFixedHeight(84)
        c.field("Links to download", self.urls, "Short links (t.co, youtu.be, bit.ly, vm.tiktok.com …) work too - "
                "Swale opens them first to find the real page.", max_width=None)
        # Paste / Download sit right under the links box (0.7): the first thing you reach for
        paste = QPushButton("Paste")
        self.btn_paste = paste
        self.go = primary("Download")
        grow = QHBoxLayout()
        grow.addStretch(1)
        grow.addWidget(paste)
        grow.addWidget(self.go)
        c.add_layout(grow)
        paste.clicked.connect(self._paste)
        self.rb_audio = QRadioButton("Audio")
        self.rb_video = QRadioButton("Video")
        grp = QButtonGroup(self)
        grp.addButton(self.rb_audio)
        grp.addButton(self.rb_video)
        (self.rb_audio if self.s.get("dl_mode") == "audio" else self.rb_video).setChecked(True)
        krow = QHBoxLayout()
        krow.addWidget(self.rb_audio)
        krow.addWidget(self.rb_video)
        krow.addStretch(1)
        c.field("Save as", krow)
        self.quality = QComboBox()
        self.container = QComboBox()
        for label, key in CONTAINERS:
            self.container.addItem(label, key)
        self.container.setCurrentIndex(max(0, self.container.findData(self.s.get("dl_container", "mp4"))))
        self.container.setToolTip("The file type you get. If the site only has another type, Swale changes it "
                                  "for you (without re-encoding when the streams fit).")
        self.fps = QComboBox()
        for label, key in FPS_Q:
            self.fps.addItem(label, key)
        self.fps.setCurrentIndex(max(0, self.fps.findData(str(self.s.get("dl_fps", "") or ""))))
        self.fps.setToolTip("Cap the frame rate (e.g. 30 fps for smaller files on phones).")
        frow = QHBoxLayout()
        frow.setSpacing(12)
        self.quality_field = Field("Quality", self.quality, max_width=300)
        self.container_field = Field("Format", self.container, max_width=240)
        self.fps_field = Field("Frame rate", self.fps, max_width=200)
        for f in (self.quality_field, self.container_field, self.fps_field):
            frow.addWidget(f, 1)
        c.add_layout(frow)

        # Advanced
        adv = QWidget()
        al = QVBoxLayout(adv)
        al.setContentsMargins(0, 4, 0, 4)
        al.setSpacing(4)
        self.cookies = QComboBox()
        for label, key in BROWSERS:
            self.cookies.addItem(label, key)
        self.cookies.setCurrentIndex(max(0, self.cookies.findData(self.s.get("dl_cookies"))))
        self.cookies.setToolTip("Use your browser's YouTube login. Helps with rate limits, age-restricted "
                                "and members-only videos. 'Firefox (Swale profile)' uses a private Firefox "
                                "profile only Swale reads - sign in once with the button.")
        cookie_row = QHBoxLayout()
        self.btn_ff_login = QPushButton("Sign in with Firefox (Swale profile)…")
        self.btn_ff_login.setToolTip("Opens Firefox with Swale's own profile. Sign in to YouTube (or the site "
                                     "you download from), close Firefox, then download as usual.")
        self.btn_ff_forget = QPushButton("Forget sign-in")
        self.btn_ff_forget.setToolTip("Deletes Swale's Firefox profile (its cookies and logins).")
        self.ff_state = QLabel("")
        self.ff_state.setObjectName("muted")
        self.cookies.setMaximumWidth(260)
        self.cookies_label = QLabel("Browser cookies")
        self.cookies_label.setStyleSheet("font-weight: 600;")
        self.cookies_label.setBuddy(self.cookies)
        cookie_row.addWidget(self.cookies_label)          # the label sits beside its dropdown (0.7)
        cookie_row.addWidget(self.cookies, 1)
        cookie_row.addWidget(self.btn_ff_login)
        cookie_row.addWidget(self.btn_ff_forget)
        cookie_row.addWidget(self.ff_state, 1)
        al.addLayout(cookie_row)
        ch = QLabel("Helps with rate limits, age-restricted and members-only videos.")
        ch.setObjectName("muted")
        ch.setWordWrap(True)
        al.addWidget(ch)
        self.subs = QCheckBox("Download subtitles (English, embedded in videos)")
        self.subs.setChecked(bool(self.s.get("dl_subtitles")))
        self.auto_subs = QCheckBox("Use auto-generated captions when a video has no subtitles")
        self.auto_subs.setChecked(bool(self.s.get("dl_auto_subs", True)))
        self.auto_subs.setEnabled(self.subs.isChecked())
        sub_box = QVBoxLayout()
        sub_box.addWidget(self.subs)
        sub_box.addWidget(self.auto_subs)
        al.addWidget(Field("Subtitles", sub_box))
        delay_row = QHBoxLayout()
        self.delay_mode = QComboBox()
        self.delay_mode.addItem("Auto (smart)", "auto")
        self.delay_mode.addItem("Custom", "custom")
        self.delay_mode.setCurrentIndex(max(0, self.delay_mode.findData(self.s.get("dl_delay_mode", "auto"))))
        self.delay = QDoubleSpinBox()
        self.delay.setRange(0, 120)
        self.delay.setDecimals(1)
        self.delay.setSuffix(" s between items")
        self.delay.setValue(float(self.s.get("dl_delay", 3)))
        self.delay_hint = QLabel("2–4 s between videos; 5–8 s for playlists of 25+; slows down "
                                 "automatically if YouTube complains")
        self.delay_hint.setObjectName("muted")
        self.delay_hint.setWordWrap(True)
        delay_row.addWidget(self.delay_mode)
        delay_row.addWidget(self.delay)
        delay_row.addWidget(self.delay_hint, 1)
        al.addWidget(Field("Playlist pacing", delay_row, max_width=None))
        self.audio_dir = FolderPicker(self.s.get("dl_audio_dir"))
        self.video_dir = FolderPicker(self.s.get("dl_video_dir"))
        al.addWidget(Field("Audio folder", self.audio_dir, max_width=None))
        al.addWidget(Field("Video folder", self.video_dir, max_width=None))
        self.adv = Collapsible("Advanced", adv, bool(self.s.get("dl_advanced_open")))
        c.add(self.adv)
        self.area.add_card(c, 0, 10)

        # ---- queue card
        qc = Card("queue", "Queue", grow=True)
        self.queue_card = qc
        self.q_summary = muted("")
        qc.head_widget(self.q_summary)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["Title", "Status", "Progress", "Details", ""])
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setAlternatingRowColors(False)
        hdr = self.tree.header()
        hdr.setSectionResizeMode(0, QHeaderView.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.Interactive)
        hdr.setSectionResizeMode(4, QHeaderView.Fixed)
        hdr.resizeSection(2, 150)
        hdr.resizeSection(3, 190)
        hdr.resizeSection(4, 140)
        self.tree.setMinimumHeight(170)
        qc.add(self.tree, 1)
        brow = FlowLayout()
        self.btn_resume = QPushButton("Resume")
        self.btn_pause = QPushButton("Pause")
        self.btn_retry = QPushButton("Retry Failed")
        self.btn_clear = QPushButton("Clear Done")
        self.btn_clear.setToolTip("Remove finished rows (failed ones stay so you can see what didn't download)")
        self.btn_clear_all = QPushButton("Clear all")
        self.btn_clear_all.setToolTip("Empty the whole queue. Stops a running download and deletes its unfinished "
                                      "file; files that already finished are never deleted.")
        self.btn_remove = QPushButton("Remove")
        self.btn_open = QPushButton("Open folder")
        for b in (self.btn_resume, self.btn_pause, self.btn_retry, self.btn_clear, self.btn_clear_all,
                  self.btn_remove):
            brow.addWidget(b)
        brow.addStretch(1)
        brow.addWidget(self.btn_open)
        qc.add_layout(brow)
        self.area.add_card(qc, 1, 20)

        self.raw = RawLog()
        root.addWidget(self.raw)

    def _wire(self) -> None:
        self.rb_audio.toggled.connect(lambda _: self._apply_mode())
        self.quality.currentIndexChanged.connect(lambda _: self.s.set(
            "dl_audio_quality" if self.rb_audio.isChecked() else "dl_video_quality", self.quality.currentData()))
        self.go.clicked.connect(self._download)
        self.btn_resume.clicked.connect(self.queue.resume)
        self.btn_pause.clicked.connect(self.queue.pause)
        self.btn_retry.clicked.connect(self.queue.retry_failed)
        self.btn_clear.clicked.connect(self.queue.clear_done)
        self.btn_clear_all.clicked.connect(self.clear_all)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.btn_remove.clicked.connect(self._remove_selected)
        self.btn_open.clicked.connect(lambda: open_folder(self._out_dir()))
        self.adv.toggled.connect(lambda on: self.s.set("dl_advanced_open", on))
        self.delay.valueChanged.connect(lambda v: self.s.set("dl_delay", v))
        self.delay_mode.currentIndexChanged.connect(self._delay_mode_changed)
        self.subs.toggled.connect(self.auto_subs.setEnabled)
        self.btn_ff_login.clicked.connect(self.firefox_login)
        self.btn_ff_forget.clicked.connect(self.firefox_forget)
        self.cookies.currentIndexChanged.connect(lambda _: self._refresh_ff_state())
        self.fps.currentIndexChanged.connect(lambda _: self.s.set("dl_fps", self.fps.currentData()))
        self.container.currentIndexChanged.connect(lambda _: self.s.set("dl_container", self.container.currentData()))
        self._refresh_ff_state()
        self._delay_mode_changed()
        self.tree.itemDoubleClicked.connect(self._row_double_clicked)
        self.b_close.clicked.connect(self.banner.hide)
        self.b_resume.clicked.connect(lambda: (self.banner.hide(), self.queue.retry_failed()))
        self.b_update.clicked.connect(lambda: (self.banner.hide(), self.request_ytdlp_update.emit()))
        self.b_cookies.clicked.connect(lambda: (self.adv.set_open(True), self.cookies.setFocus(),
                                                self.cookies.showPopup()))
        self.b_rec.clicked.connect(lambda: self.request_tab.emit("Recorder"))
        q = self.queue
        q.changed.connect(self._rebuild_rows)
        q.item_updated.connect(self._update_row)
        q.log.connect(self.raw.append)
        q.friendly_error.connect(self.show_error)
        q.message.connect(lambda m: self.status.showMessage(m, 8000))
        q.running_changed.connect(lambda _: self._summary())

    def _delay_mode_changed(self, *_):
        custom = self.delay_mode.currentData() == "custom"
        self.s.set("dl_delay_mode", self.delay_mode.currentData())
        self.delay.setVisible(custom)
        self.delay_hint.setVisible(not custom)

    def _apply_mode(self) -> None:
        audio = self.rb_audio.isChecked()
        want = self.s.get("dl_audio_quality" if audio else "dl_video_quality")
        if audio:
            fill_format_combo(self.quality, qm.audio_format_key(want), extra_top=AUDIO_TOP)
        else:
            self.quality.blockSignals(True)
            self.quality.clear()
            for label, key in VIDEO_Q:
                self.quality.addItem(label, key)
            self.quality.setCurrentIndex(max(0, self.quality.findData(want)))
            self.quality.blockSignals(False)
        self.container_field.setVisible(not audio)
        self.fps_field.setVisible(not audio)
        self.audio_dir.setEnabled(True)

    def _out_dir(self) -> str:
        return self.audio_dir.path() if self.rb_audio.isChecked() else self.video_dir.path()

    def _paste(self) -> None:
        t = QGuiApplication.clipboard().text().strip()
        if t:
            cur = self.urls.toPlainText().strip()
            self.urls.setPlainText((cur + "\n" + t).strip())

    def current_opts(self) -> dict:
        audio = self.rb_audio.isChecked()
        return dict(kind="audio" if audio else "video", quality=self.quality.currentData(),
                    container=self.container.currentData(), fps=self.fps.currentData(),
                    cookies=self.cookies.currentData(),
                    subtitles=self.subs.isChecked(), auto_subs=self.auto_subs.isChecked(),
                    out_dir=self._out_dir())

    def _download(self) -> None:
        urls = self.urls.toPlainText().split()
        if not urls:
            self.status.showMessage("Paste a link first.", 4000)
            return
        opts = self.current_opts()
        self.store_settings()
        self.urls.clear()
        self.banner.hide()
        self.queue.add_urls(urls, opts)

    def _remove_selected(self) -> None:
        ids = [it.data(0, Qt.UserRole) for it in self.tree.selectedItems()]
        if ids:
            self.queue.remove(ids)

    # ---- Clear all / Download again ---------------------------------------------
    def _confirm_dialog(self, title: str, text: str) -> bool:
        box = QMessageBox(QMessageBox.Question, title, text, QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def clear_all(self) -> bool:
        """Empty the queue. Asks first only when something is downloading, waiting or paused."""
        if not self.queue.items:
            return False
        if self.queue.pending() and not self.confirm(
                "Clear all", "Stop and clear everything?\n\nThe running download stops and its unfinished "
                             "file is deleted. Files that already finished stay where they are."):
            return False
        self.queue.clear_all()
        self.banner.hide()
        return True

    def download_again(self, ids: list[str] | None = None) -> int:
        """Queue the given (or selected) rows again with the settings currently picked above."""
        if ids is None:
            ids = [it.data(0, Qt.UserRole) for it in self.tree.selectedItems()]
        ids = [i for i in ids if self.queue.get(i)]
        if not ids:
            return 0
        self.store_settings()
        return len(self.queue.download_again(ids, self.current_opts()))

    def _context_menu(self, pos) -> None:
        row = self.tree.itemAt(pos)
        if row is None:
            return
        if not row.isSelected():
            self.tree.clearSelection()
            row.setSelected(True)
        ids = [it.data(0, Qt.UserRole) for it in self.tree.selectedItems()]
        menu = QMenu(self)
        again = menu.addAction("Download again")
        folder = menu.addAction("Open folder")
        remove = menu.addAction("Remove")
        self._last_menu = menu
        act = menu.exec(self.tree.viewport().mapToGlobal(pos))
        if act is again:
            self.download_again(ids)
        elif act is folder:
            it = self.queue.get(ids[0])
            if it:
                open_folder(str(qm.item_out_dir(it)))
        elif act is remove:
            self.queue.remove(ids)

    def _row_double_clicked(self, row: QTreeWidgetItem, _col: int) -> None:
        item = self.queue.get(row.data(0, Qt.UserRole))
        if item and item.error:
            self.show_error(FriendlyError(**item.error))
        elif item:
            open_folder(item.out_dir)

    # ---- queue view ---------------------------------------------------------
    def _rebuild_rows(self) -> None:
        self.tree.clear()
        self._rows.clear()
        for it in self.queue.items:
            row = QTreeWidgetItem([it.title, "", "", ""])
            row.setData(0, Qt.UserRole, it.id)
            self.tree.addTopLevelItem(row)
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setTextVisible(True)
            self.tree.setItemWidget(row, 2, bar)
            again = QPushButton("Download again")
            again.setObjectName("rowbtn")
            again.setToolTip("Download this link again with the settings picked above "
                             "(saved under a new name - nothing is overwritten)")
            again.clicked.connect(lambda _=False, i=it.id: self.download_again([i]))
            # in a holder: the view shows its cell widgets itself, so hiding must happen inside
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.addWidget(again)
            self.tree.setItemWidget(row, 4, holder)
            self._rows[it.id] = row
            self._paint(it, row)
        self._summary()

    def _update_row(self, item_id: str) -> None:
        it = self.queue.get(item_id)
        row = self._rows.get(item_id)
        if it and row:
            self._paint(it, row)
            if it.status in (qm.DONE, qm.FAILED, qm.RATE_LIMITED):
                self._summary()

    def _paint(self, it, row: QTreeWidgetItem) -> None:
        row.setText(0, it.title)
        row.setToolTip(0, it.url)
        row.setText(1, f"● {it.status}")
        row.setForeground(1, QColor(STATUS_COLORS.get(it.status, "#999")))
        row.setText(3, it.detail or "")
        row.setToolTip(3, (it.error or {}).get("hint", it.detail or ""))
        bar = self.tree.itemWidget(row, 2)
        if isinstance(bar, QProgressBar):
            bar.setValue(int(it.progress * 10))
            bar.setFormat(f"{it.progress:.0f}%")
        again = self.again_button(row)
        if again is not None:
            again.setVisible(it.status == qm.DONE)

    def again_button(self, row: QTreeWidgetItem) -> QPushButton | None:
        """The row's "Download again" button (shown only once the row is Done)."""
        holder = self.tree.itemWidget(row, 4)
        return holder.findChild(QPushButton) if holder is not None else None

    def _summary(self) -> None:
        c = self.queue.counts()
        parts = [f"{n} {k.lower()}" for k, n in c.items() if n]
        state = "running" if self.queue.running else "idle"
        self.q_summary.setText(f"  {state} · " + (", ".join(parts) if parts else "empty"))

    # ---- errors -------------------------------------------------------------
    def show_error(self, fe: FriendlyError) -> None:
        self.b_title.setText("⚠  " + fe.title)
        self.b_msg.setText(fe.message)
        self.b_hint.setText(fe.hint)
        self.b_resume.setVisible(ACT_RESUME in fe.actions)
        self.b_update.setVisible(ACT_UPDATE in fe.actions)
        self.b_cookies.setVisible(ACT_COOKIES in fe.actions)
        self.b_rec.setVisible(ACT_RECORDER in fe.actions)
        self.banner.show()

    # ---- Firefox (Swale profile) ------------------------------------------------
    def _refresh_ff_state(self) -> None:
        swale_ff = self.cookies.currentData() == "firefox-swale"
        self.btn_ff_login.setVisible(swale_ff)
        self.ff_state.setVisible(swale_ff)
        ready = browser_login.profile_ready()
        self.btn_ff_forget.setVisible(swale_ff and ready)
        if swale_ff:
            self.ff_state.setText("Signed in - cookies ready." if ready else "Not signed in yet.")

    def firefox_forget(self) -> None:
        browser_login.forget_login()
        self.status.showMessage("Swale's Firefox profile was deleted.", 8000)
        self._refresh_ff_state()

    def firefox_login(self) -> list[str] | None:
        urls = self.urls.toPlainText().split()
        url = browser_login.LOGIN_URL if not urls or "youtu" in urls[0] else urls[0]
        try:
            cmd = browser_login.open_login(url)
        except Exception as e:  # noqa: BLE001
            self.status.showMessage(str(e), 10000)
            return None
        self.cookies.setCurrentIndex(max(0, self.cookies.findData("firefox-swale")))
        self.s.set("dl_cookies", "firefox-swale")
        self.status.showMessage("Firefox opened with Swale's profile - sign in, close Firefox, then download.", 12000)
        self.ff_state.setText("Firefox is open - sign in, then close it.")
        return cmd

    # ---- yt-dlp -------------------------------------------------------------
    # yt-dlp source / updates live in the Settings tab; this tab only follows them.
    def invalidate_ytdlp(self) -> None:
        self._yt_cache = None

    # ---- settings -----------------------------------------------------------
    def store_settings(self) -> None:
        audio = self.rb_audio.isChecked()
        self.s.set("dl_mode", "audio" if audio else "video")
        self.s.set("dl_audio_quality" if audio else "dl_video_quality", self.quality.currentData())
        self.s.set("dl_container", self.container.currentData())
        self.s.set("dl_fps", self.fps.currentData())
        self.s.set("dl_cookies", self.cookies.currentData())
        self.s.set("dl_subtitles", self.subs.isChecked())
        self.s.set("dl_auto_subs", self.auto_subs.isChecked())
        self.s.set("dl_delay_mode", self.delay_mode.currentData())
        self.s.set("dl_delay", self.delay.value())
        self.s.set("dl_audio_dir", self.audio_dir.path())
        self.s.set("dl_video_dir", self.video_dir.path())

    def shutdown(self) -> None:
        self.store_settings()
        self.queue.shutdown()
