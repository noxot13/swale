"""Swale's offline manual: Markdown topics -> one HTML page opened in the default browser.

* Core topics: ``swale/notes/*.md`` (one file per topic, inline HTML allowed - see
  ``swale.core.markdown`` for the syntax). Front matter sets ``title``, ``order`` and ``summary``.
* Add-ons contribute pages while they are installed: an add-on object with a ``notes_dir()``
  method (or ``notes_dir`` attribute) pointing at a folder of ``*.md`` files. Official add-ons
  ship theirs inside the add-on package, so an add-on update brings its own help.
* ``<!-- windows -->`` / ``<!-- linux -->`` blocks give per-OS text from the same file.
* The page is self-contained (CSS + JS inline, no network): sticky sidebar, live search,
  collapsible sections and deep links (``index.html#downloader``, ``#download-again``...).

``build()`` writes ``<data_dir>/manual/index.html`` and returns its path; ``open_manual()``
builds it and opens it with the desktop's default browser.
"""
from __future__ import annotations

import html
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from swale import APP_NAME, __version__
from swale.core.markdown import for_platform, front_matter, render

CORE_NOTES = Path(__file__).resolve().parent.parent / "notes"


@dataclass
class Topic:
    id: str
    title: str
    order: float
    html: str
    summary: str = ""
    source: str = "core"              # "core" or the add-on's name
    heading: str = ""                 # the page's own "# Title" (shown on the page; ``title`` in the sidebar)
    headings: list = field(default_factory=list)   # [(level, id, html)] below the title


def _read_topic(path: Path, platform: str, used: dict, source: str, default_order: float) -> Topic | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    meta, body = front_matter(raw)
    body = for_platform(body, platform)
    if meta.get("platform") and meta["platform"] not in (platform, "windows" if platform == "win32" else "linux"):
        return None
    out, heads = render(body, used)
    if not out.strip():
        return None
    h1 = heads[0][2] if heads and heads[0][0] == 1 else ""
    title = meta.get("title") or (html.unescape(re.sub(r"<[^>]+>", "", h1)) if h1 else path.stem)
    tid = heads[0][1] if heads and heads[0][0] == 1 else re.sub(r"\W+", "-", path.stem.lower())
    # the topic's own h1 becomes the section header; keep the rest of the body
    if heads and heads[0][0] == 1:
        out = re.sub(r"\A\s*<h1 id=\"[^\"]*\">.*?</h1>\s*", "", out, count=1, flags=re.S)
        heads = heads[1:]
    try:
        order = float(meta.get("order", default_order))
    except ValueError:
        order = default_order
    return Topic(tid, title, order, out, summary=meta.get("summary", ""), source=source, headings=heads,
                 heading=h1 or html.escape(title))


def addon_note_dirs(addons=None) -> list[tuple[str, Path]]:
    """(add-on name, folder) for every *installed* add-on that ships manual pages."""
    found = []
    if addons is None:
        addons = []
        try:
            from swale.addons.official import official_addons
            addons += list(official_addons())
        except Exception:  # noqa: BLE001 - add-on trouble never breaks the manual
            pass
    for a in addons:
        if hasattr(a, "is_installed") and not _installed(a):
            continue                       # official add-on that isn't installed: no pages
        d = getattr(a, "notes_dir", None)
        try:
            d = d() if callable(d) else d
        except Exception:  # noqa: BLE001
            d = None
        if d and Path(d).is_dir():
            found.append((getattr(a, "name", "Add-on"), Path(d)))
    return found


def _installed(a) -> bool:
    try:
        return bool(a.is_installed())
    except Exception:  # noqa: BLE001
        return False


def topics(platform: str | None = None, addon_dirs: list[tuple[str, Path]] | None = None,
           core_dir: Path | None = None) -> list[Topic]:
    platform = platform or sys.platform
    used: dict = {}
    out: list[Topic] = []
    own = _override_notes() if core_dir is None else {}
    for n, p in enumerate(sorted((core_dir or CORE_NOTES).glob("*.md"))):
        t = _read_topic(own.pop(p.name, p), platform, used, "core", 10 + n)   # your copy replaces Swale's page
        if t:
            out.append(t)
    for n, p in enumerate(sorted(own.values())):                            # your extra pages
        t = _read_topic(p, platform, used, "core", 900 + n)
        if t:
            out.append(t)
    dirs = addon_note_dirs() if addon_dirs is None else addon_dirs
    for k, (name, d) in enumerate(dirs):
        for n, p in enumerate(sorted(Path(d).glob("*.md"))):
            t = _read_topic(p, platform, used, name, 1000 + 100 * k + n)
            if t:
                out.append(t)
    out.sort(key=lambda t: (t.source != "core", t.order))
    return out


def _override_notes() -> dict:
    """Your own manual pages: <data>/swale/overrides/notes/*.md (a file named like one of Swale's
    pages replaces it; others are added). Updates never touch that folder."""
    try:
        from swale.paths import overrides_dir
        d = overrides_dir() / "notes"
        return {p.name: p for p in d.glob("*.md")} if d.is_dir() else {}
    except Exception:  # noqa: BLE001
        return {}


def body_html(platform: str | None = None, addon_dirs=None) -> str:
    """All topics as plain HTML (no page chrome) - handy for tests and simple viewers."""
    head = f'<p class="m">{APP_NAME} v{__version__}</p>\n'
    return head + "\n".join(f'<h1 id="{t.id}">{t.heading}</h1>\n{t.html}'
                            for t in topics(platform, addon_dirs))


def _theme() -> dict:
    from swale import theme
    return {k: getattr(theme, k) for k in ("ACCENT", "ACCENT_DARK", "BG", "PANEL", "PANEL2", "BORDER",
                                           "TEXT", "MUTED")}


CSS = """
:root { --accent:%(ACCENT)s; --accent2:%(ACCENT_DARK)s; --bg:%(BG)s; --panel:%(PANEL)s;
  --panel2:%(PANEL2)s; --border:%(BORDER)s; --text:%(TEXT)s; --muted:%(MUTED)s; }
* { box-sizing: border-box; }
html { scroll-behavior: smooth; scroll-padding-top: 16px; }
body { margin: 0; background: var(--bg); color: var(--text); font: 15px/1.6 system-ui, -apple-system,
  "Segoe UI", "Noto Sans", Ubuntu, Cantarell, sans-serif; }
a { color: var(--accent); text-decoration: none; } a:hover { text-decoration: underline; }
.layout { display: flex; min-height: 100vh; }
nav { position: sticky; top: 0; align-self: flex-start; width: 280px; flex: none; height: 100vh;
  overflow-y: auto; background: var(--panel); border-right: 1px solid var(--border); padding: 18px 14px; }
nav .brand { font-size: 20px; font-weight: 700; margin: 0 6px 2px; }
nav .brand small { color: var(--muted); font-weight: 400; font-size: 13px; margin-left: 6px; }
nav .tag { color: var(--muted); font-size: 13px; margin: 0 6px 12px; }
#q { width: 100%%; padding: 8px 10px; border-radius: 8px; border: 1px solid var(--border);
  background: var(--panel2); color: var(--text); font-size: 14px; outline: none; }
#q:focus { border-color: var(--accent); }
#count { color: var(--muted); font-size: 12px; margin: 6px 6px 8px; min-height: 16px; }
nav ul { list-style: none; margin: 0; padding: 0; }
nav li a { display: block; padding: 5px 10px; border-radius: 7px; color: var(--muted); }
nav li a:hover { background: var(--panel2); color: var(--text); text-decoration: none; }
nav li a.active { color: var(--text); background: var(--panel2); box-shadow: inset 3px 0 0 var(--accent); }
nav li.sub a { padding-left: 24px; font-size: 13.5px; }
nav .group { color: var(--muted); font-size: 11.5px; text-transform: uppercase; letter-spacing: .08em;
  margin: 14px 10px 4px; }
main { flex: 1; min-width: 0; padding: 28px 40px 80px; max-width: 920px; }
section.topic { background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
  margin: 0 0 16px; }
section.topic > details > summary { list-style: none; cursor: pointer; padding: 14px 20px;
  display: flex; align-items: baseline; gap: 12px; }
section.topic > details > summary::-webkit-details-marker { display: none; }
section.topic > details > summary::before { content: "▸"; color: var(--accent); transition: transform .15s;
  display: inline-block; }
section.topic > details[open] > summary::before { transform: rotate(90deg); }
section.topic h1 { margin: 0; font-size: 22px; }
section.topic .summary { color: var(--muted); font-size: 13.5px; }
section.topic .from { margin-left: auto; color: var(--accent); font-size: 12px; border: 1px solid var(--accent2);
  border-radius: 99px; padding: 0 8px; white-space: nowrap; }
.content { padding: 0 24px 14px 44px; }
h2 { color: var(--accent); font-size: 17px; margin: 18px 0 6px; }
h3 { font-size: 15px; margin: 14px 0 4px; } h4 { font-size: 14px; margin: 12px 0 4px; }
h1 .anchor, h2 .anchor, h3 .anchor, h4 .anchor { margin-left: 8px; color: var(--muted); opacity: 0;
  font-weight: 400; font-size: .8em; }
h1:hover .anchor, h2:hover .anchor, h3:hover .anchor, h4:hover .anchor { opacity: 1; }
li { margin: 4px 0; } ul, ol { padding-left: 22px; }
code, kbd { background: var(--panel2); border: 1px solid var(--border); border-radius: 5px; padding: 0 5px;
  font: 13px ui-monospace, "Cascadia Mono", "DejaVu Sans Mono", monospace; }
pre { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px;
  overflow-x: auto; } pre code { border: 0; background: none; padding: 0; }
blockquote { margin: 10px 0; padding: 8px 14px; border-left: 3px solid var(--accent);
  background: var(--panel2); border-radius: 0 8px 8px 0; } blockquote p { margin: 4px 0; }
table { border-collapse: collapse; margin: 8px 0; } th, td { border: 1px solid var(--border);
  padding: 5px 10px; text-align: left; } th { background: var(--panel2); }
hr { border: 0; border-top: 1px solid var(--border); margin: 16px 0; }
mark { background: var(--accent2); color: var(--text); border-radius: 3px; padding: 0 1px; }
.hidden { display: none !important; }
#none { color: var(--muted); display: none; padding: 20px; }
footer { color: var(--muted); font-size: 12.5px; margin-top: 30px; }
@media (max-width: 760px) { .layout { display: block; } nav { position: static; width: auto; height: auto; }
  main { padding: 18px; } .content { padding: 0 16px 12px 20px; } }
"""

JS = r"""
(function () {
  const q = document.getElementById('q'), count = document.getElementById('count');
  const sections = Array.from(document.querySelectorAll('section.topic'));
  const links = Array.from(document.querySelectorAll('nav a[href^="#"]'));
  const none = document.getElementById('none');
  const blocks = s => Array.from(s.querySelectorAll('.content > *'));
  sections.forEach(s => blocks(s).forEach(b => b.dataset.orig = b.innerHTML));
  function clearMarks(s) { blocks(s).forEach(b => { if (b.dataset.marked) { b.innerHTML = b.dataset.orig;
    delete b.dataset.marked; } b.classList.remove('hidden'); }); }
  function mark(el, words) {
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const nodes = []; while (walker.nextNode()) nodes.push(walker.currentNode);
    const re = new RegExp('(' + words.map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')', 'gi');
    nodes.forEach(n => { if (!re.test(n.nodeValue)) return; re.lastIndex = 0;
      const span = document.createElement('span'); span.innerHTML = n.nodeValue
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(re, '<mark>$1</mark>');
      n.parentNode.replaceChild(span, n); });
  }
  function search() {
    const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    let hits = 0;
    sections.forEach(s => {
      clearMarks(s);
      const det = s.querySelector('details');
      if (!words.length) { s.classList.remove('hidden'); det.open = det.dataset.wasOpen !== '0'; return; }
      if (det.dataset.wasOpen === undefined) det.dataset.wasOpen = det.open ? '1' : '0';
      const title = s.querySelector('summary').textContent.toLowerCase();
      const titleHit = words.every(w => title.includes(w));
      let any = false;
      blocks(s).forEach(b => {
        const t = b.textContent.toLowerCase();
        const hit = titleHit || words.every(w => t.includes(w));
        // headings stay visible when anything in the topic matches
        if (hit) { any = true; mark(b, words); b.dataset.marked = '1'; hits++; }
        else if (!/^H[1-4]$/.test(b.tagName)) b.classList.add('hidden');
      });
      s.classList.toggle('hidden', !any); det.open = any;
    });
    if (!words.length) { sections.forEach(s => delete s.querySelector('details').dataset.wasOpen); }
    count.textContent = words.length ? (hits ? hits + ' match' + (hits === 1 ? '' : 'es') : '') : '';
    none.style.display = words.length && !hits ? 'block' : 'none';
    links.forEach(a => { const s = document.getElementById(a.dataset.topic);
      a.parentElement.classList.toggle('hidden', !!(s && s.classList.contains('hidden'))); });
  }
  q.addEventListener('input', search);
  document.addEventListener('keydown', e => {
    if ((e.key === '/' || (e.key === 'f' && (e.ctrlKey || e.metaKey) && e.shiftKey)) && document.activeElement !== q) {
      e.preventDefault(); q.focus(); q.select(); }
    if (e.key === 'Escape' && document.activeElement === q) { q.value = ''; search(); q.blur(); }
  });
  function openTarget() {
    const id = decodeURIComponent(location.hash.slice(1)); if (!id) return;
    const el = document.getElementById(id); if (!el) return;
    const det = el.closest('section.topic') && el.closest('section.topic').querySelector('details');
    if (det) det.open = true;
    el.scrollIntoView();
  }
  window.addEventListener('hashchange', openTarget); openTarget();
  document.getElementById('expand').addEventListener('click', e => { e.preventDefault();
    const open = !sections.every(s => s.querySelector('details').open);
    sections.forEach(s => s.querySelector('details').open = open);
    e.target.textContent = open ? 'Collapse all' : 'Expand all'; });
  // highlight the sidebar entry of the section in view
  const targets = links.map(a => document.getElementById(a.getAttribute('href').slice(1))).filter(Boolean);
  const io = new IntersectionObserver(es => es.forEach(en => { if (!en.isIntersecting) return;
    links.forEach(a => a.classList.toggle('active', a.getAttribute('href') === '#' + en.target.id)); }),
    { rootMargin: '0px 0px -70% 0px' });
  targets.forEach(t => io.observe(t));
})();
"""


def page_html(platform: str | None = None, addon_dirs=None) -> str:
    platform = platform or sys.platform
    ts = topics(platform, addon_dirs)
    nav, secs = [], []
    group = None
    for t in ts:
        g = "Swale" if t.source == "core" else "Add-ons"
        if g != group:
            nav.append(f'<li class="group">{g}</li>')
            group = g
        nav.append(f'<li><a href="#{t.id}" data-topic="{t.id}">{html.escape(t.title)}</a></li>')
        for level, hid, th in t.headings:
            if level == 2:
                nav.append(f'<li class="sub"><a href="#{hid}" data-topic="{t.id}">{re.sub(r"<[^>]+>", "", th)}</a></li>')
        badge = f'<span class="from">{html.escape(t.source)}</span>' if t.source != "core" else ""
        summary = f'<span class="summary">{html.escape(t.summary)}</span>' if t.summary else ""
        secs.append(f'<section class="topic" id="{t.id}"><details open><summary><h1>{t.heading}</h1>'
                    f'{summary}{badge}</summary><div class="content">\n{t.html}\n</div></details></section>')
    osname = "Windows" if platform == "win32" else "Linux"
    title = f"{APP_NAME} {__version__} - Notes"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="generator" content="{APP_NAME} {__version__}">
<style>{CSS % _theme()}</style></head>
<body><div class="layout">
<nav><div class="brand">{APP_NAME}<small>v{__version__}</small></div>
<div class="tag">Notes · works offline · {osname}</div>
<input id="q" type="search" placeholder="Search the notes  ( / )" autocomplete="off" aria-label="Search">
<div id="count"></div>
<ul>{''.join(nav)}</ul>
<div class="group"><a href="#" id="expand">Collapse all</a></div>
</nav>
<main>
<div id="none">Nothing found. Try fewer or different words.</div>
{chr(10).join(secs)}
<footer>{APP_NAME} {__version__} · this page was made by Swale from its built-in notes{' and installed add-ons' if any(t.source != 'core' for t in ts) else ''}.</footer>
</main></div>
<script>{JS}</script>
<script type="application/json" id="topics">{json.dumps([t.id for t in ts])}</script>
</body></html>
"""


def manual_dir() -> Path:
    from swale.paths import data_dir
    return data_dir() / "manual"


def build(out_dir: Path | None = None, platform: str | None = None, addon_dirs=None, addons=None) -> Path:
    """addons: add-on objects to take pages from (None = the installed official add-ons);
    addon_dirs: explicit [(name, folder)] instead (tests)."""
    if addon_dirs is None and addons is not None:
        addon_dirs = addon_note_dirs(addons)
    out = Path(out_dir) if out_dir else manual_dir()
    out.mkdir(parents=True, exist_ok=True)
    path = out / "index.html"
    text = page_html(platform, addon_dirs)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path


def manual_url(path: Path, anchor: str = ""):
    from PySide6.QtCore import QUrl
    url = QUrl.fromLocalFile(str(path))
    if anchor:
        url.setFragment(anchor)
    return url


def open_manual(anchor: str = "", opener=None, addons=None) -> Path:
    """Build the manual and open it in the default browser. Returns the page's path."""
    path = build(addons=addons)
    url = manual_url(path, anchor)
    if opener is None:
        from PySide6.QtGui import QDesktopServices
        opener = QDesktopServices.openUrl
    opener(url)
    return path
