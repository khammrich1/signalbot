"""Text formatting for announcements (bold, italic, underline, strikethrough, monospace).

The message box is a rich-text editor. What gets stored (broadcasts table, History, saved invite
wording) is the *stored text*:

* a message without formatting is stored exactly as typed (plain text), so everything behaves as before;
* a formatted message is stored as a small HTML fragment made only of <b> <i> <u> <s> <tt> tags, <br> line
  breaks and escaped text, starting with FORMAT_PREFIX (an invisible marker + a tag).

Because the marker can never be typed or pasted by the user, text somebody typed such as "<b>x</b>",
"**sale**", "<3", "a & b" or "Tom_and_Jerry" is always sent literally.

At send time the stored text is turned into (plain text, formatting spans). {first_name} / {name} are
filled in first, and the inserted names are treated as literal text, so a name containing "<" or "&"
can never change the formatting. The Telegram service then sends the plain text together with
Telegram formatting entities (no HTML/Markdown parsing at all), so nothing can fail to parse.
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Optional

FORMAT_MARK = "\u2063"                    # invisible separator, stripped from anything the user types
FORMAT_PREFIX = FORMAT_MARK + "<bfmt>"    # start of every stored formatted message
STYLES = ("b", "i", "u", "s", "tt")       # bold, italic, underline, strikethrough, monospace (nesting order)
STYLE_NAMES = {"b": "Bold", "i": "Italic", "u": "Underline", "s": "Strikethrough", "tt": "Monospace"}

Span = tuple[str, int, int]               # (style, utf-16 offset, utf-16 length)


# ------------------------------------------------------------------ helpers
def utf16_len(s: str) -> int:
    """Telegram entity offsets count UTF-16 code units (emoji outside the BMP count as 2)."""
    return len(s.encode("utf-16-le")) // 2


def _clean(text: str) -> str:
    return (text or "").replace(FORMAT_MARK, "").replace("\r\n", "\n").replace("\r", "\n")


def is_formatted(stored: str) -> bool:
    return bool(stored) and stored.startswith(FORMAT_PREFIX)


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


# ------------------------------------------------------------------ runs <-> stored text
Runs = list  # list[(text, tuple_of_styles)]


def runs_to_stored(runs: Runs) -> str:
    """[(text, styles)] -> stored text (plain when no run has a style)."""
    runs = [(_clean(t), tuple(s for s in STYLES if s in st)) for t, st in runs]
    runs = [(t, st) for t, st in runs if t]
    if not any(st for _, st in runs):
        return "".join(t for t, _ in runs)
    out, open_tags = [FORMAT_PREFIX], []
    for text, styles in runs:
        # close tags that are no longer wanted (and anything nested inside them), then open new ones
        keep = 0
        while keep < len(open_tags) and keep < len(styles) and open_tags[keep] == styles[keep]:
            keep += 1
        for tag in reversed(open_tags[keep:]):
            out.append(f"</{tag}>")
        open_tags = open_tags[:keep]
        for tag in styles[keep:]:
            out.append(f"<{tag}>")
            open_tags.append(tag)
        out.append(_escape(text).replace("\n", "<br>"))
    for tag in reversed(open_tags):
        out.append(f"</{tag}>")
    return "".join(out)


class _RunParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.runs: Runs = []
        self.stack: list[str] = []

    def _add(self, text: str):
        if text:
            self.runs.append((text, tuple(s for s in STYLES if s in self.stack)))

    def handle_starttag(self, tag, attrs):
        if tag in STYLES:
            self.stack.append(tag)
        elif tag == "br":
            self._add("\n")
        # any other tag (never produced by us) is ignored; its text is kept

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self._add("\n")

    def handle_endtag(self, tag):
        if tag in self.stack:
            while self.stack:
                if self.stack.pop() == tag:
                    break

    def handle_data(self, data):
        self._add(data)


def stored_to_runs(stored: str) -> Runs:
    stored = stored or ""
    if not is_formatted(stored):
        t = _clean(stored)
        return [(t, ())] if t else []
    p = _RunParser()
    p.feed(stored[len(FORMAT_PREFIX):])
    p.close()
    return p.runs


def plain_text(stored: str) -> str:
    """The text as the recipient sees it, without formatting."""
    if not is_formatted(stored):
        return stored or ""
    return "".join(t for t, _ in stored_to_runs(stored))


def visible_length(stored: str) -> int:
    """Characters Telegram counts (UTF-16 units, formatting not counted)."""
    return utf16_len(plain_text(stored))


def normalize_stored(stored: str) -> str:
    """Re-serialize (drops empty tags, merges neighbours). Plain text is returned unchanged."""
    if not is_formatted(stored):
        return stored or ""
    return runs_to_stored(stored_to_runs(stored))


# ------------------------------------------------------------------ placeholders
_PLACEHOLDER = re.compile(r"\{(first_name|name)\}")


def render_stored(stored: str, first: str, full: str) -> str:
    """Fill {first_name} / {name} in stored text. Inserted names are always literal text."""
    values = {"first_name": first, "name": full}
    if not is_formatted(stored):
        return _PLACEHOLDER.sub(lambda m: values[m.group(1)], stored or "")
    runs = []
    for text, styles in stored_to_runs(stored):
        pos = 0
        for m in _PLACEHOLDER.finditer(text):
            runs.append((text[pos:m.start()], styles))
            runs.append((_clean(values[m.group(1)]), styles))   # same style as the placeholder
            pos = m.end()
        runs.append((text[pos:], styles))
    return runs_to_stored(runs)


# ------------------------------------------------------------------ output
def to_plain_and_spans(stored: str) -> tuple[str, list[Span]]:
    """Stored text -> (plain text, [(style, utf16_offset, utf16_length)])."""
    if not is_formatted(stored):
        return stored or "", []
    runs = stored_to_runs(stored)
    plain = "".join(t for t, _ in runs)
    spans: list[Span] = []
    for style in STYLES:
        start: Optional[int] = None
        pos = 0
        for text, styles in runs:
            n = utf16_len(text)
            if style in styles:
                if start is None:
                    start = pos
            elif start is not None:
                spans.append((style, start, pos - start))
                start = None
            pos += n
        if start is not None:
            spans.append((style, start, pos - start))
    spans = _trim_whitespace(plain, spans)
    spans.sort(key=lambda s: (s[1], STYLES.index(s[0])))
    return plain, spans


def _trim_whitespace(plain: str, spans: list[Span]) -> list[Span]:
    """Don't format leading/trailing spaces or line breaks inside a span (Telegram drops those anyway)."""
    # map utf16 offsets to python indices
    idx, u = [], 0
    for ch in plain:
        idx.append(u)
        u += 2 if ord(ch) > 0xFFFF else 1
    idx.append(u)
    u2i = {}
    for i, off in enumerate(idx):
        u2i[off] = i
    out = []
    for style, off, length in spans:
        a, b = u2i.get(off), u2i.get(off + length)
        if a is None or b is None:
            continue
        while a < b and plain[a].isspace():
            a += 1
        while b > a and plain[b - 1].isspace():
            b -= 1
        if b > a:
            out.append((style, idx[a], idx[b] - idx[a]))
    return out


def _serialize_display(runs: Runs) -> str:
    out, open_tags = [], []
    for text, styles in runs:
        keep = 0
        while keep < len(open_tags) and keep < len(styles) and open_tags[keep] == styles[keep]:
            keep += 1
        for tag in reversed(open_tags[keep:]):
            out.append(f"</{tag}>")
        open_tags = list(open_tags[:keep])
        for tag in styles[keep:]:
            out.append(_DISPLAY_OPEN.get(tag, f"<{tag}>"))
            open_tags.append(tag)
        out.append(_escape(text).replace("\n", "<br>"))
    for tag in reversed(open_tags):
        out.append(f"</{tag}>")
    return "".join(out)


_DISPLAY_OPEN = {"tt": "<tt style='font-family:Consolas,\'Courier New\',monospace'>"}


def to_display_html(stored: str) -> str:
    """Safe HTML for the preview bubble: every character escaped, only our own formatting tags, <br> lines."""
    return _serialize_display(stored_to_runs(stored))


def map_runs_text(runs: Runs, fn) -> Runs:
    """Apply fn(text) -> text to the text of every run (used for Unicode "font" styling).

    Adjacent runs are merged by runs_to_stored, so styles are kept exactly.
    """
    return [(fn(t), st) for t, st in runs]
