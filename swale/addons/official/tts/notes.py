"""TTS & Ambience help pages. Since 0.5.0 they are Markdown files in ``notes/`` that Swale's
manual (Notes → Open notes) picks up while the add-on is installed. ``NOTES_HTML`` is kept for
older code that embedded the add-on's help directly."""
from __future__ import annotations

from pathlib import Path

NOTES_DIR = Path(__file__).with_name("notes")


def pages() -> list[Path]:
    return sorted(NOTES_DIR.glob("*.md"))


def _html() -> str:
    try:
        from swale.core.markdown import front_matter, render_html
    except ImportError:  # pragma: no cover - a core without the renderer
        return ""
    out = []
    for p in pages():
        _meta, body = front_matter(p.read_text(encoding="utf-8"))
        out.append(render_html(body.replace("\n# ", "\n## ").replace("# ", "## ", 1)
                               if body.lstrip().startswith("# ") else body))
    return "\n".join(out)


NOTES_HTML = _html()
