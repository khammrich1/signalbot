""""Font" choices for messages: Unicode mathematical / typographic alphabets.

Telegram has no font picker, but styled Unicode letters (𝐀𝐁𝐂, 𝓐𝓑𝓒, ᴀʙᴄ ...) are ordinary text, so they
show up styled on iOS, Android and Desktop. Applying a "font" here swaps plain letters and digits for
their styled look-alikes; "Normal" swaps them back.

{first_name} and {name} are never changed, so personalisation keeps working. Emoji, punctuation and
letters that have no styled version are left as they are.
"""
from __future__ import annotations

import re

FONTS = [
    ("normal", "Normal"),
    ("serif_bold", "Serif Bold"),
    ("serif_italic", "Serif Italic"),
    ("sans_bold", "Sans Bold"),
    ("script", "Script"),
    ("small_caps", "Small Caps"),
    ("double_struck", "Double-Struck"),
]
FONT_KEYS = tuple(k for k, _ in FONTS)

_PLACEHOLDER = re.compile(r"\{(first_name|name)\}")


def _seq(start: int, chars: str) -> dict[str, str]:
    return {c: chr(start + i) for i, c in enumerate(chars)}


def _letters(upper: int, lower: int, upper_fix=None, lower_fix=None) -> dict[str, str]:
    m = _seq(upper, "ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    m.update(_seq(lower, "abcdefghijklmnopqrstuvwxyz"))
    m.update(upper_fix or {})
    m.update(lower_fix or {})
    return m


def _digits(start: int) -> dict[str, str]:
    return _seq(start, "0123456789")


_SMALL_CAPS = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxyᴢ"))   # x has no small-cap form; capitals map to the same glyphs
_SMALL_CAPS.update({k.upper(): v for k, v in list(_SMALL_CAPS.items())})

_MAPS: dict[str, dict[str, str]] = {
    "serif_bold": {**_letters(0x1D400, 0x1D41A), **_digits(0x1D7CE)},
    "serif_italic": _letters(0x1D434, 0x1D44E, lower_fix={"h": "\u210e"}),
    "sans_bold": {**_letters(0x1D5D4, 0x1D5EE), **_digits(0x1D7EC)},
    "script": _letters(0x1D4D0, 0x1D4EA),          # bold script: every letter exists
    "small_caps": dict(_SMALL_CAPS),
    "double_struck": {
        **_letters(0x1D538, 0x1D552,
                   upper_fix={"C": "\u2102", "H": "\u210d", "N": "\u2115", "P": "\u2119",
                              "Q": "\u211a", "R": "\u211d", "Z": "\u2124"}),
        **_digits(0x1D7D8)},
}

# styled character -> plain character (for "Normal" and switching between fonts)
_REVERSE: dict[str, str] = {}
for _m in _MAPS.values():
    for _plain, _styled in _m.items():
        _REVERSE.setdefault(_styled, _plain)
# also accept the non-bold script letters people may paste from other "fancy text" tools
for _plain, _styled in _letters(0x1D49C, 0x1D4B6, upper_fix={
        "B": "\u212c", "E": "\u2130", "F": "\u2131", "H": "\u210b", "I": "\u2110", "L": "\u2112",
        "M": "\u2133", "R": "\u211b", "e": "\u212f", "g": "\u210a", "o": "\u2134"}).items():
    _REVERSE.setdefault(_styled, _plain)


def unstyle(text: str) -> str:
    """Turn styled letters/digits back into plain ASCII; everything else unchanged."""
    return "".join(_REVERSE.get(ch, ch) for ch in text or "")


def has_styled(text: str) -> bool:
    return any(ch in _REVERSE for ch in text or "")


def apply_font(text: str, font: str) -> str:
    """Restyle text with one of FONT_KEYS. Placeholders {first_name}/{name} are kept intact."""
    if font not in FONT_KEYS:
        raise ValueError(f"unknown font {font!r}")
    text = text or ""
    out, pos = [], 0
    for m in list(_PLACEHOLDER.finditer(text)) + [None]:
        chunk = text[pos:m.start()] if m else text[pos:]
        plain = unstyle(chunk)
        if font == "normal":
            out.append(plain)
        else:
            mp = _MAPS[font]
            out.append("".join(mp.get(ch, ch) for ch in plain))
        if m:
            out.append(m.group(0))
            pos = m.end()
    return "".join(out)


def sample(font: str) -> str:
    """Short preview such as 'Serif Bold  𝐀𝐁𝐂 𝐚𝐛𝐜 𝟏𝟐𝟑' for the Font menu."""
    label = dict(FONTS)[font]
    return f"{label}    {apply_font('ABC abc 123', font)}"
