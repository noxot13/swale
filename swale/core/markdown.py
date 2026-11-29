"""A tiny Markdown renderer for Swale's manual (pure Python, no dependencies).

Supported - enough for help pages, nothing more:

* ``# h1`` .. ``#### h4`` (each heading gets an ``id`` for deep links; ``## Title {#my-id}`` sets it)
* paragraphs, ``---`` rules, ``> quotes`` (``> **Tip:**`` style call-outs)
* ``-`` / ``*`` and ``1.`` lists, nested by indenting two or more spaces
* ```` ``` ```` fenced code blocks, ``| a | b |`` tables
* inline: ``**bold**``, ``*italic*`` / ``_italic_``, ```code```, ``[text](url)``, ``<https://url>``,
  ``Ctrl+C`` as ``<kbd>`` with ``[[Ctrl+C]]``
* **inline HTML is passed through** (``<b>``, ``<span class=...>``, whole ``<div>`` blocks);
  ``&`` / ``<`` that aren't HTML are escaped.
* platform blocks: ``<!-- windows -->…<!-- /windows -->`` and ``<!-- linux -->…<!-- /linux -->``
  are kept only on that platform (see ``for_platform``).
* front matter: a first block of ``key: value`` lines between ``---`` lines (title, order, ...).
"""
from __future__ import annotations

import html
import re

_HTML_TAG = re.compile(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>|<!--.*?-->|&(?:[A-Za-z]+|#\d+|#x[0-9a-fA-F]+);")
_PLAT = re.compile(r"<!--\s*(windows|linux|mac)\s*-->(.*?)<!--\s*/\1\s*-->", re.S | re.I)
_PLAT_LINES = re.compile(r"^[ \t]*<!--\s*(windows|linux|mac)\s*-->[ \t]*\n(.*?)^[ \t]*<!--\s*/\1\s*-->[ \t]*(?:\n|\Z)",
                         re.S | re.I | re.M)


def slug(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).lower()
    text = re.sub(r"[^\w\s-]", "", text)
    return re.sub(r"[\s_-]+", "-", text).strip("-") or "section"


def front_matter(src: str) -> tuple[dict, str]:
    """Split ``---\\nkey: value\\n---`` off the top. Returns (meta, rest)."""
    m = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*\n", src, re.S)
    if not m:
        return {}, src
    meta = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(":")
        if sep and k.strip():
            meta[k.strip().lower()] = v.strip()
    return meta, src[m.end():]


def for_platform(src: str, platform: str) -> str:
    """Keep ``<!-- windows -->`` blocks on win32, ``<!-- linux -->`` blocks elsewhere."""
    want = "windows" if platform == "win32" else "mac" if platform == "darwin" else "linux"
    keep = lambda m: m.group(2) if m.group(1).lower() == want else ""  # noqa: E731
    return _PLAT.sub(keep, _PLAT_LINES.sub(keep, src))   # whole-line blocks first (no stray blank lines)


def _escape_text(s: str) -> str:
    """Escape &, <, > except where they form HTML tags / entities (inline HTML stays)."""
    out, pos = [], 0
    for m in _HTML_TAG.finditer(s):
        out.append(html.escape(s[pos:m.start()], quote=False))
        out.append(m.group(0))
        pos = m.end()
    out.append(html.escape(s[pos:], quote=False))
    return "".join(out)


def inline(s: str) -> str:
    codes: list[str] = []

    def keep(h: str) -> str:
        codes.append(h)
        return f"\x00{len(codes) - 1}\x00"
    s = re.sub(r"`([^`]+)`", lambda m: keep(f"<code>{html.escape(m.group(1), quote=False)}</code>"), s)
    s = re.sub(r"\[\[([^\]]+)\]\]", lambda m: keep("+".join(f"<kbd>{html.escape(k.strip())}</kbd>"
                                                            for k in m.group(1).split("+"))), s)
    s = re.sub(r"<(https?://[^>\s]+)>", lambda m: keep(f'<a href="{html.escape(m.group(1))}">'
                                                       f'{html.escape(m.group(1))}</a>'), s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)",
               lambda m: keep(f'<a href="{html.escape(m.group(2))}">') + m.group(1) + keep("</a>"), s)
    s = _escape_text(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"<i>\1</i>", s)
    s = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<i>\1</i>", s)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], s)


_LIST = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_HEAD = re.compile(r"^(#{1,4})\s+(.*?)\s*#*\s*$")


def render(src: str, heading_ids: dict | None = None, id_prefix: str = "") -> tuple[str, list]:
    """Markdown -> (html, headings). headings = [(level, id, text_html)]."""
    lines = src.replace("\r\n", "\n").replace("\t", "    ").split("\n")
    out: list[str] = []
    heads: list[tuple[int, str, str]] = []
    used = heading_ids if heading_ids is not None else {}
    para: list[str] = []
    i = 0

    def flush():
        if para:
            out.append(f"<p>{inline(' '.join(x.strip() for x in para))}</p>")
            para.clear()

    def unique(base: str) -> str:
        base = id_prefix + base
        n = used.get(base, 0)
        used[base] = n + 1
        return base if n == 0 else f"{base}-{n + 1}"

    while i < len(lines):
        line = lines[i]
        st = line.strip()
        if not st:
            flush()
            i += 1
            continue
        if st.startswith("```"):
            flush()
            lang = st[3:].strip()
            body = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                body.append(lines[i])
                i += 1
            i += 1
            cls = f' class="lang-{html.escape(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>{html.escape(chr(10).join(body), quote=False)}</code></pre>")
            continue
        m = _HEAD.match(st)
        if m and not line.startswith("    "):
            flush()
            level, text = len(m.group(1)), m.group(2)
            cm = re.search(r"\s*\{#([\w-]+)\}$", text)
            if cm:
                text = text[:cm.start()]
                hid = unique(cm.group(1))
            else:
                hid = unique(slug(text))
            th = inline(text)
            heads.append((level, hid, th))
            out.append(f'<h{level} id="{hid}">{th}<a class="anchor" href="#{hid}" '
                       f'title="Link to this section">#</a></h{level}>')
            i += 1
            continue
        if re.fullmatch(r"(-{3,}|\*{3,}|_{3,})", st):
            flush()
            out.append("<hr>")
            i += 1
            continue
        if st.startswith(">"):
            flush()
            body = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                body.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            inner, h2 = render("\n".join(body), used, id_prefix)
            heads.extend(h2)
            out.append(f"<blockquote>{inner}</blockquote>")
            continue
        if st.startswith("|") and i + 1 < len(lines) and re.fullmatch(r"\|?[\s:|-]+\|?", lines[i + 1].strip()) \
                and "-" in lines[i + 1]:
            flush()

            def cells(row: str) -> list[str]:
                row = row.strip().strip("|")
                return [c.strip() for c in row.split("|")]
            head = cells(st)
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(cells(lines[i]))
                i += 1
            t = ["<table><thead><tr>", *[f"<th>{inline(c)}</th>" for c in head], "</tr></thead><tbody>"]
            for r in rows:
                t.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>")
            t.append("</tbody></table>")
            out.append("".join(t))
            continue
        if _LIST.match(line):
            flush()
            block = []
            while i < len(lines):
                ln = lines[i]
                if not ln.strip():
                    # a blank line ends the list unless the next line continues it
                    nxt = _LIST.match(lines[i + 1]) if i + 1 < len(lines) else None
                    if nxt and block and len(nxt.group(1)) == len(_LIST.match(block[0]).group(1)) \
                            and nxt.group(2)[0].isdigit() != _LIST.match(block[0]).group(2)[0].isdigit():
                        break                     # a different kind of list starts
                    if i + 1 < len(lines) and (nxt or lines[i + 1].startswith("  ")):
                        i += 1
                        continue
                    break
                lm = _LIST.match(ln)
                if lm and block and len(lm.group(1)) == len(_LIST.match(block[0]).group(1)) \
                        and lm.group(2)[0].isdigit() != _LIST.match(block[0]).group(2)[0].isdigit():
                    break
                if not lm and not ln.startswith(" ") and block:
                    # lazy continuation of the previous item's text
                    if _HEAD.match(ln.strip()) or ln.strip().startswith(("```", ">", "|", "<")):
                        break
                block.append(ln)
                i += 1
            out.append(_render_list(block, used, id_prefix))
            continue
        if st.startswith("<") and _HTML_TAG.match(st) and not para:
            # raw HTML block: passed through until a blank line
            body = []
            while i < len(lines) and lines[i].strip():
                body.append(lines[i])
                i += 1
            out.append("\n".join(body))
            continue
        para.append(line)
        i += 1
    flush()
    return "\n".join(out), heads


def _render_list(block: list[str], used: dict, id_prefix: str) -> str:
    first = _LIST.match(block[0])
    base = len(first.group(1))
    ordered = first.group(2)[0].isdigit()
    items: list[list[str]] = []
    for ln in block:
        m = _LIST.match(ln)
        if m and len(m.group(1)) <= base + 1:
            items.append([m.group(3)])
        elif items:
            items[-1].append(ln[base + 2:] if ln.startswith(" " * (base + 2)) else ln.strip())
    tag = "ol" if ordered else "ul"
    parts = [f"<{tag}>"]
    for it in items:
        text = [it[0]]
        rest = it[1:]
        while rest and not _LIST.match(rest[0]):
            text.append(rest.pop(0).strip())
        li = inline(" ".join(t for t in text if t))
        if rest:
            inner, _h = render("\n".join(rest), used, id_prefix)
            li += inner
        parts.append(f"<li>{li}</li>")
    parts.append(f"</{tag}>")
    return "".join(parts)


def render_html(src: str) -> str:
    return render(src)[0]
