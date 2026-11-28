"""Notes tab: short, scannable help + quick actions."""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QTextBrowser, QVBoxLayout, QWidget

from swale import __version__
from swale.theme import ACCENT, MUTED

def _tts_notes() -> str:
    try:
        from swale.addons.official.tts.notes import NOTES_HTML
        return NOTES_HTML
    except Exception:  # noqa: BLE001 - an add-on problem never breaks the Notes tab
        return ""


NOTES = f"""
<style>
h2 {{ color: {ACCENT}; margin-top: 18px; margin-bottom: 4px; font-size: 13pt; }}
li {{ margin: 3px 0; }}
p, li {{ line-height: 140%; }}
.m {{ color: {MUTED}; }}
</style>
<h1>Swale <span class="m" style="font-size:10pt">v{__version__}</span></h1>
<p class="m">A swale slows water down and lets it soak in where it's useful. Swale does the same for media.</p>

<h2>What Swale does</h2>
<ul>
<li><b>Downloader</b> - saves videos or audio from YouTube and 1,000+ sites (MP3 320 kbps / 48 kHz by default, or FLAC, ALAC, WAV, Opus, AAC, Vorbis or the original stream untouched), whole playlists included, and resumes where it left off.</li>
<li><b>Recorder</b> - records what your computer is playing and saves one tagged file per song, with its cover art.</li>
<li><b>Converter</b> - turns audio into any of those formats, shrinks big videos (phone presets included), upscales small ones, or swaps MKV ↔ MP4 in seconds (uses your GPU when it can: NVIDIA, AMD or Intel, otherwise the CPU).</li>
<li><b>TTS &amp; Ambience</b> (optional add-on) - turns scripts into natural offline speech with a background bed.</li>
<li><b>Settings</b> - app-wide options: desktop shortcut, <b>Components &amp; updates</b> (Swale, yt-dlp, deno, ffmpeg, add-ons) and the Kokoro model folder. Each tab keeps its own save folder on that tab.</li>
</ul>

<h2>What is DRM?</h2>
<p>DRM (Digital Rights Management) is encryption that locks a stream so only the official app can play it - no downloader can (or legally should) unlock it.
Crunchyroll, Netflix, Disney+, Spotify and Amazon Music streams are DRM-locked; for streaming music, use the <b>Recorder</b> tab instead.</p>

<h2>Downloader tips</h2>
<ul>
<li><b>Auto (smart)</b> pacing waits 2-4 s between videos (5-8 s for playlists of 25+) and slows down by itself if YouTube complains, so big playlists finish instead of getting blocked.</li>
<li>Stopped half-way? Press <b>Resume</b> - finished items are skipped.</li>
<li>Strange YouTube errors are usually fixed by updating yt-dlp in <b>Settings → Components &amp; updates</b> (or <b>Update yt-dlp</b>).</li>
<li><b>Audio formats</b>: <b>Original (no re-encode)</b> keeps the site's own stream exactly as it is (usually Opus or AAC - the best quality, no conversion). <b>FLAC</b> / <b>ALAC</b> / <b>WAV</b> are lossless containers (they can't add quality the source didn't have, but nothing more is lost). <b>Opus</b> is the most efficient lossy format, <b>AAC (M4A)</b> plays everywhere including Apple devices, <b>Vorbis</b> is the classic OGG format, <b>MP3</b> is the safest choice for old players and cars.</li>
<li><b>Video</b>: up to 2160p (4K), with an optional <b>frame-rate cap</b> (60 / 30 / 24 fps) to keep files small. Containers: <b>MP4</b> (plays everywhere; H.264 + AAC preferred), <b>MKV</b> (holds any codec, subtitles and chapters), <b>WebM</b> (VP9/AV1 + Opus, great for the web) or <b>Original</b> (whatever the site serves, no remux).</li>
<li><b>Site helpers</b>: some sites need a little help. <b>Suno</b> links (suno.com/song/…, /s/ share links) are handled by Swale itself: title, artist and cover art are added, and the file is saved in the format you picked (choose <i>Original</i> for the untouched AAC stream). For pages yt-dlp doesn't know, Swale looks for an audio / video file on the page as a fallback.</li>
<li><b>Sign in with Firefox (Swale profile)</b>: for videos that need you to be logged in (age-restricted, members-only), press <b>Sign in with Firefox (Swale profile)…</b> - Firefox opens with a separate Swale profile; log in there and close it. Swale then uses only that profile's cookies, never your everyday browser's. <b>Forget sign-in</b> deletes that profile.</li>
</ul>

<h2>Recorder tips</h2>
<ul>
<li>Press <b>Start</b>, then play your album or playlist. Leave it running - each song becomes its own file.</li>
<li><b>Split when song title changes</b> (default) follows the player's "now playing" info, so quiet parts never cut a song in two. Files are named <i>Artist - Title</i> with album and cover art added.</li>
<li>Cover art is grabbed the moment the player shows it (even if it arrives a few seconds late), so fast-changing players such as short-video feeds still get the right picture.</li>
<li>No song info from your player? Switch to <b>Split on silence</b> (default: 1.5 s below -50 dB) and turn off crossfade in the player.</li>
<li>Keep other sounds (notifications, videos) off while recording.</li>
</ul>

<h2>Converter tips</h2>
<ul>
<li>Cover art comes along: audio files keep their embedded picture, and a video turned into audio gets its own cover (its embedded art, or a clean frame from about 2 s in). MP3, M4A (AAC / ALAC), FLAC and Opus / Vorbis (OGG) all carry covers; WAV can't.</li>
<li>Shrinking a video or switching MKV ↔ MP4 keeps any embedded cover picture.</li>
<li>Every conversion gets its own row. Convert the same file again (another format, or the same one) and a new row appears - earlier results stay listed. <b>Clear</b> empties the list; <b>Remove</b> drops the selected rows.</li>
<li><b>Save next to the original</b> is off by default; Swale remembers your choice.</li>
</ul>

<h2>Shrinking &amp; upscaling video</h2>
<ul>
<li><b>Shrink presets</b>: <b>High quality</b> keeps the size and frame rate (CRF 21 on the CPU) - visibly identical, still smaller. <b>Balanced</b> - max 1080p, CRF 24. <b>Small</b> - max 720p, CRF 28. <b>Phone · 1080p</b> - 1080p at most 30 fps, CRF 26. <b>Phone · 720p</b> - the smallest: 720p, 30 fps, CRF 29. Lower CRF = better and bigger.</li>
<li>Sizes always mean the <b>short side</b>, so a portrait phone video (1080×1920) counts as 1080p and is never squeezed sideways. Swale never enlarges while shrinking, and only lowers the frame rate when the source is faster.</li>
<li>Every preset now uses <b>320 kbps</b> audio by default.</li>
<li><b>Advanced video options</b> (the Shrink and Upscale modes): quality (CRF / CQ; <i>Preset</i> = the preset's value), resolution, frame-rate cap, codec (<b>H.264</b> plays everywhere, <b>H.265 / HEVC</b> is ~40% smaller, <b>AV1</b> smallest but slow without a recent GPU), encoder speed (slower = smaller at the same quality) and the audio codec + bitrate.</li>
<li><b>Keep original audio (copy)</b> copies the sound untouched (no quality loss, fastest). If the original audio can't go into an MP4 (e.g. PCM or Vorbis), Swale converts it to AAC 320 kbps instead and says so in the log.</li>
<li><b>Upscale video</b> enlarges to 720p / 1080p / 1440p / 4K with the sharp <b>Lanczos</b> filter. It makes small videos fit big screens nicely but can't invent detail that isn't there.</li>
</ul>

<h2>MP4 or MKV?</h2>
<ul>
<li><b>MP4</b> plays on everything - phones, TVs, browsers, editors, messaging apps. Use it when sharing.</li>
<li><b>MKV</b> holds anything: several audio tracks, subtitles, chapters and any codec. Great for archiving; some phones, TVs and editors won't open it.</li>
<li><b>Change container</b> swaps between them in seconds without re-encoding (no quality loss). Subtitle formats MP4 can't hold are dropped, with a note in the log.</li>
</ul>

{_tts_notes()}
<h2>Kokoro model files</h2>
<ul>
<li>Installing TTS &amp; Ambience first looks for <i>kokoro-v1.0.onnx</i> and <i>voices-v1.0.bin</i> already on your computer (for example in ~/TTS, ~/kokoro… or the Hugging Face cache) and reuses them, skipping the ~335 MB download. Only the small Python packages are installed.</li>
<li><b>Settings → Kokoro TTS model</b> shows the folder in use; <b>Browse…</b> picks another, <b>Auto-detect</b> searches again.</li>
<li>If Swale downloaded its own copy and another copy exists, <b>Delete local duplicate…</b> removes just Swale's copy (after a Yes/No check showing the exact files and size). The add-on stays installed.</li>
</ul>

<h2>Add-ons</h2>
<ul>
<li>The <b>Add-ons</b> tab installs optional extras like <b>TTS &amp; Ambience</b>. Removing one deletes its Python packages and Swale's own model copy - never model files Swale reused from elsewhere.</li>
<li>Add-ons can be updated on their own, without a new Swale: <b>Install add-on package…</b> takes a <i>swale-addon-…zip</i> file. Swale checks it, keeps the previous version as a backup and uses the new one after a restart. <b>Settings → Components &amp; updates → Roll back</b> returns to the previous version.</li>
</ul>

<h2>Components &amp; updates</h2>
<ul>
<li><b>Settings → Components &amp; updates</b> lists everything Swale relies on: <b>Swale</b> itself, <b>yt-dlp</b>, <b>deno</b>, <b>ffmpeg</b>, add-ons and the <b>Kokoro</b> runtime and model. <b>Check all</b> shows the newest versions with each download's size and the total.</li>
<li><b>Update selected</b> / <b>Update all</b>: each component is backed up first, installed, then tested (e.g. ffmpeg must encode a test sound). If the test fails, Swale puts the old copy back automatically. <b>Roll back selected</b> undoes an update by hand.</li>
<!--comp-os--><li>Updated yt-dlp / deno / ffmpeg go into Swale's own folder (~/.local/share/swale/bin) and are used first; system copies from your package manager are never touched. Rolling back Swale's first copy simply returns to the system one.</li>
<li>Swale itself: the AppImage updates in place (with a backup); the AUR package updates with your AUR helper (the command is shown - roll back with <code>sudo pacman -U</code> and the older package in /var/cache/pacman/pkg); Windows runs the new installer.</li><!--/comp-os-->
</ul>

<h2>Installing &amp; updating</h2>
<ul>
<li>Works with <b>PipeWire</b> and <b>PulseAudio</b>. The AUR package (Arch / CachyOS) brings the core tools for you: ffmpeg, yt-dlp, deno and playerctl (Swale falls back to gdbus for song info if playerctl is missing). The Windows version bundles ffmpeg, yt-dlp and deno.</li>
<li>The <b>AppImage</b> (any recent x86_64 distro: Ubuntu / Pop!_OS 22.04+, Debian 12+, Fedora, Arch...) carries its own Python and Qt but uses the <b>ffmpeg</b> from your system - install it with your package manager (Debian / Ubuntu / Pop!_OS: <code>sudo apt install ffmpeg</code>), or let <b>Components &amp; updates</b> fetch one just for Swale. <b>Settings &gt; Update yt-dlp</b> downloads a yt-dlp just for Swale; YouTube downloads also want <b>deno</b> (deno.com, also available under Components &amp; updates). Add-ons install with the AppImage's own pip.</li>
<li>The AppImage adds a <b>Swale (AppImage)</b> entry to your app launcher the first time it runs and keeps it pointing at the AppImage if you move it (<b>Settings → AppImage</b> turns this off). It also carries its own <b>playerctl</b> for song names; <b>Install the bundled playerctl</b> copies it out for Swale's use, untick to remove it.</li>
<li><b>Settings</b> has <b>Check for updates</b> (new Swale versions), <b>Update yt-dlp</b>, <b>Components &amp; updates</b>, and <b>Create / Remove desktop shortcut</b>.</li>
</ul>
"""

# ---- Windows: same help, with the Linux-only parts swapped for Windows ones ---------------
WINDOWS_DOWNLOADER = """<li><b>Browser cookies on Windows</b>: Chrome and Edge lock (and encrypt) their cookie file while they are open, so yt-dlp often can't read it. Use <b>Firefox</b> for cookies, or fully close Chrome / Edge first (check the system tray).</li>
"""
WINDOWS_RECORDER = """<li>On Windows the Recorder captures <b>WASAPI loopback</b> - exactly what goes to your speakers or headphones. <b>Default output</b> follows whatever device Windows is playing on; you can also pick one device.</li>
<li>Song info and cover art come from <b>Windows Media Session</b> (the media overlay you see with the volume keys): Spotify, browsers, the Media Player app and most music apps show up there.</li>
"""
WINDOWS_COMPONENTS = """<li>Updated yt-dlp / deno / ffmpeg go into %LOCALAPPDATA%\\swale\\bin and are used before the copies bundled with Swale (which are never changed). Rolling back Swale's first copy simply returns to the bundled one.</li>
<li>Swale itself updates by running the new setup .exe; to go back, run the previous setup .exe again.</li>"""
WINDOWS_INSTALL = """<h2>Installing &amp; updating</h2>
<ul>
<li>The Windows version bundles its own Python, Qt and tools in its <b>bin</b> folder: <b>ffmpeg</b> / <b>ffprobe</b>, <b>yt-dlp</b> and <b>deno</b> (for YouTube). Nothing else to install.</li>
<li>Recording uses <b>WASAPI loopback</b>; track names and cover art use <b>Windows Media Session</b>.</li>
<li>Installed <b>for me only</b> (no admin) or <b>for all users</b> (Program Files) - either way every Windows user keeps their own settings in %APPDATA%\\swale and their own Music / Videos folders.</li>
<li><b>Settings</b> has <b>Check for updates</b> (new Swale versions), <b>Update yt-dlp</b> (downloads a fresh yt-dlp.exe into %LOCALAPPDATA%\\swale\\bin, used from then on), <b>Components &amp; updates</b> (newer ffmpeg / deno / yt-dlp copies in that same folder, each backed up and checked, with Roll back) and <b>Create / Remove desktop shortcut</b>.</li>
<li>Add-ons such as <b>TTS &amp; Ambience</b> install with Swale's own Python into %LOCALAPPDATA%\\swale\\addons.</li>
<li>Something odd? Start <b>Swale-debug.bat</b> (in Swale's folder) to see messages in a console window; errors also go to %LOCALAPPDATA%\\swale\\swale.log.</li>
</ul>
"""


def notes_html(platform: str | None = None) -> str:
    """The Notes page for this OS (Windows gets Windows-specific recorder/cookie/install text)."""
    if (platform or sys.platform) != "win32":
        return NOTES
    s = NOTES
    s = s.replace("<h2>Downloader tips</h2>\n<ul>\n", "<h2>Downloader tips</h2>\n<ul>\n" + WINDOWS_DOWNLOADER, 1)
    s = s.replace("<h2>Recorder tips</h2>\n<ul>\n", "<h2>Recorder tips</h2>\n<ul>\n" + WINDOWS_RECORDER, 1)
    a, _x, rest = s.partition("<!--comp-os-->")
    _y, _z, b = rest.partition("<!--/comp-os-->")
    s = a + WINDOWS_COMPONENTS + b
    head, _sep, _tail = s.partition("<h2>Installing &amp; updating</h2>")
    return head + WINDOWS_INSTALL


class NotesTab(QWidget):
    title = "Notes"
    icon = "help-about"

    def __init__(self, settings=None, status=None, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 14, 22, 14)
        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        self.browser.setHtml(notes_html())
        self.browser.setMinimumHeight(520)
        lay.addWidget(self.browser, 1)

    def shutdown(self) -> None:
        pass
