"""Turn yt-dlp / ffmpeg error output into plain English + a next step."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from swale.platform.pkg import install_hint

# Actions the UI knows how to offer as buttons.
ACT_RESUME = "resume"
ACT_UPDATE = "update_ytdlp"
ACT_COOKIES = "cookies"
ACT_RECORDER = "recorder"


@dataclass
class FriendlyError:
    category: str
    title: str
    message: str
    hint: str = ""
    actions: list[str] = field(default_factory=list)
    raw: str = ""

    @property
    def status(self) -> str:
        return "Rate-Limited" if self.category == "rate_limit" else "Failed"


_RULES: list[tuple[str, re.Pattern, dict]] = [
    ("rate_limit", re.compile(r"HTTP Error 429|Too Many Requests|confirm you.?re not a bot|"
                              r"rate.?limit|This content isn.?t available, try again later", re.I), dict(
        title="YouTube is asking us to slow down",
        message="YouTube temporarily rate-limited this connection (too many downloads in a short time). "
                "Nothing is broken and your progress is saved.",
        hint="Wait 15-60 minutes and press Resume. If it keeps happening, pick your browser under "
             "Advanced > Browser cookies (be signed in to YouTube there) and raise the playlist delay.",
        actions=[ACT_RESUME, ACT_COOKIES])),
    ("player_changed", re.compile(r"n challenge|nsig|signature (extraction|function)|"
                                  r"addOnDisposeCallback|Unable to extract|player.*(js|script)|"
                                  r"Requested format is not available|jsc|JS runtime|"
                                  r"Some formats may be missing", re.I), dict(
        title="YouTube changed its player",
        message="YouTube updated the script it uses to protect video links, and this copy of yt-dlp "
                "doesn't understand the new version yet.",
        hint="Press 'Update yt-dlp' - fixes usually land within a day or two. Then press Retry Failed.",
        actions=[ACT_UPDATE, ACT_RESUME])),
    ("drm", re.compile(r"DRM|Widevine|PlayReady|This video is DRM protected|"
                       r"The requested site is known to use DRM", re.I), dict(
        title="This site is DRM-locked",
        message="The stream is encrypted (DRM), so it can't be downloaded - by Swale or any honest tool.",
        hint="For music (Amazon Music, Spotify, etc.) use the Recorder tab: play it and Swale records "
             "what you hear, splitting it into tracks.",
        actions=[ACT_RECORDER])),
    ("unsupported", re.compile(r"Unsupported URL|is not a valid URL|No video formats found", re.I), dict(
        title="Swale can't read this link",
        message="yt-dlp doesn't recognise this address, or the page has no video/audio on it.",
        hint="Double-check the link. If it's a streaming music service, use the Recorder tab instead.",
        actions=[ACT_RECORDER])),
    ("private", re.compile(r"Private video|members.only|Join this channel|This video is private", re.I), dict(
        title="This video is private",
        message="The uploader made it private or members-only.",
        hint="If you have access, choose your browser under Advanced > Browser cookies and retry.",
        actions=[ACT_COOKIES])),
    ("age", re.compile(r"age.restricted|confirm your age|inappropriate for some users", re.I), dict(
        title="Age-restricted video",
        message="YouTube needs a signed-in, age-verified account to show this.",
        hint="Sign in to YouTube in your browser, pick that browser under Advanced > Browser cookies, "
             "then Retry Failed.",
        actions=[ACT_COOKIES, ACT_RESUME])),
    ("unavailable", re.compile(r"Video unavailable|has been removed|no longer available|"
                               r"not available in your country|blocked it in your country|"
                               r"HTTP Error 404|account associated with this video has been terminated", re.I), dict(
        title="Video unavailable",
        message="It was removed, blocked in your country, or the link is wrong.",
        hint="Nothing to fix on your side - skip it with Clear Done/Retry later.")),
    ("network", re.compile(r"timed out|Connection reset|Connection refused|Temporary failure in name|"
                           r"Name or service not known|Network is unreachable|Read timed out|"
                           r"IncompleteRead|getaddrinfo failed|Remote end closed|SSL", re.I), dict(
        title="Connection dropped",
        message="The internet connection hiccupped mid-download. Partial files are kept.",
        hint="Check your connection and press Resume - it continues where it stopped.",
        actions=[ACT_RESUME])),
    ("disk", re.compile(r"No space left on device|Permission denied|Read-only file system", re.I), dict(
        title="Can't write the file",
        message="The output folder is full or not writable.",
        hint="Free some space or pick another output folder under Advanced.")),
    ("ffmpeg", re.compile(r"ffmpeg not found|ffprobe and ffmpeg not found|Postprocessing:", re.I), dict(
        title="Converting the file failed",
        message="The download worked but ffmpeg couldn't convert/merge it.",
        hint=f"Make sure ffmpeg is installed ({install_hint('ffmpeg')}), then Retry Failed.",
        actions=[ACT_RESUME])),
]


def _error_lines(raw: str) -> str:
    lines = [l for l in raw.splitlines() if "ERROR" in l or "WARNING" in l]
    return "\n".join(lines) or raw


def parse_error(raw: str, returncode: int | None = None) -> FriendlyError:
    focus = _error_lines(raw)
    # Check ERROR lines first so a harmless WARNING doesn't win.
    for text in (("\n".join(l for l in raw.splitlines() if "ERROR" in l)), focus, raw):
        if not text:
            continue
        for cat, rx, info in _RULES:
            if rx.search(text):
                return FriendlyError(category=cat, raw=raw, **info)
    last = next((l for l in reversed(raw.splitlines()) if l.strip()), "")
    last = re.sub(r"^\s*ERROR:\s*(\[[^\]]+\]\s*)?", "", last)
    return FriendlyError(
        category="unknown", title="Something went wrong",
        message=(last[:300] or f"The tool stopped with code {returncode}."),
        hint="Try Retry Failed. If it repeats, try 'Update yt-dlp' and check 'Show raw log'.",
        actions=[ACT_RESUME, ACT_UPDATE], raw=raw)
