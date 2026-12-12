"""Message box with formatting buttons (Bold, Italic, Underline, Strikethrough, Monospace),
a "Font" menu (Unicode styled letters), an emoji picker, and Clear formatting.

The editor is a rich-text QTextEdit, so formatted text looks formatted while typing, like in Telegram.
`stored_text()` / `set_stored_text()` convert to and from the stored format in `tgbroadcast.formatting`.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QKeySequence, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QTabWidget, QTextEdit,
                               QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from .. import formatting as fmt
from .. import unicode_fonts as ufonts

MONO_FAMILIES = ["Consolas", "Courier New", "monospace"]
_BUTTON_STYLE = {
    "b": "font-weight: bold;",
    "i": "font-style: italic;",
    "u": "text-decoration: underline;",
    "s": "text-decoration: line-through;",
    "tt": "font-family: Consolas, 'Courier New', monospace;",
}
_LABELS = {"b": "Bold", "i": "Italic", "u": "Underline", "s": "Strikethrough", "tt": "Monospace"}
_TIPS = {
    "b": "Bold (Ctrl+B). Select text first, or click and keep typing.",
    "i": "Italic (Ctrl+I). Select text first, or click and keep typing.",
    "u": "Underline (Ctrl+U). Select text first, or click and keep typing.",
    "s": "Strikethrough. Select text first, or click and keep typing.",
    "tt": "Monospace (Ctrl+Shift+M): fixed-width text, good for codes, prices and links.",
}

# Standard Unicode emoji, grouped. Every one is a single emoji that shows on phones and desktop.
EMOJI_CATEGORIES: list[tuple[str, list[str]]] = [
    ("Popular", ["😀", "😃", "😄", "😁", "😊", "🙂", "😉", "😍", "🥰", "😘", "😎", "🤩",
                 "🤗", "🤔", "😅", "😂", "🤣", "😇", "🥳", "👍", "👎", "👏", "🙏", "💪",
                 "👋", "🤝", "✌", "🤞", "👌", "❤", "🧡", "💛", "💚", "💙", "💜", "🖤"]),
    ("Announcements", ["📢", "📣", "🔔", "🔊", "📰", "📌", "📍", "📝", "🆕", "🆙", "🆓", "🔝",
                      "❗", "‼", "⁉", "⚠", "🚨", "✅", "☑", "❌", "⛔", "🚫", "⏰", "⏳",
                      "📅", "📆", "🕐", "🔥", "💥", "✨", "⭐", "🌟", "💡", "🎯", "👀", "💬"]),
    ("Business & money", ["💰", "💵", "💴", "💶", "💷", "💳", "💸", "💲", "🏷", "🛒", "🛍", "📦",
                         "📈", "📉", "📊", "💼", "🏢", "🏪", "🏠", "🔑", "🔒", "🔓", "📞", "📱",
                         "💻", "📧", "✉", "📩", "🔗", "🧾", "🤝", "🏆"]),
    ("Celebration", ["🎉", "🎊", "🎈", "🎁", "🎂", "🍰", "🥂", "🍾", "🍻", "🍺", "🎆", "🎇",
                    "✨", "🎵", "🎶", "🎤", "🏅", "🥇", "🎟", "🎫", "🌹", "💐", "🍀", "☀"]),
    ("Arrows & symbols", ["➡", "⬅", "⬆", "⬇", "↗", "↘", "↙", "↖", "↪", "↩", "🔄", "▶",
                         "◀", "⏩", "•", "▪", "▫", "◆", "◇", "✔", "✖", "➕", "➖", "✳",
                         "©", "®", "™", "ℹ", "〰", "💯", "🔴", "🟢"]),
    ("Faces & people", ["😀", "🙂", "🙃", "😋", "😜", "🤪", "🤨", "🧐", "🤓", "😏", "😌", "😴",
                       "😪", "😷", "🤒", "🤕", "🥶", "🥵", "😳", "🥺", "😢", "😭", "😤", "😡",
                       "🤯", "😱", "😬", "🙄", "😶", "😐", "😈", "👻", "👶", "👨", "👩", "🧓"]),
]
EMOJI_COLUMNS = 12


def _styles_of(cf: QTextCharFormat) -> tuple:
    st = []
    if cf.fontWeight() >= QFont.Bold:
        st.append("b")
    if cf.fontItalic():
        st.append("i")
    if cf.fontUnderline():
        st.append("u")
    if cf.fontStrikeOut():
        st.append("s")
    if cf.fontFixedPitch():
        st.append("tt")
    return tuple(st)


class MessageEditor(QTextEdit):
    """Rich-text message box. Plain messages round-trip exactly as typed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptRichText(True)   # pasted bold/italic from a web page or Word is kept
        self._default_families = [self.font().family()]

    def _set_style(self, cf: QTextCharFormat, style: str, on: bool) -> None:
        if style == "b":
            cf.setFontWeight(QFont.Bold if on else QFont.Normal)
        elif style == "i":
            cf.setFontItalic(on)
        elif style == "u":
            cf.setFontUnderline(on)
        elif style == "s":
            cf.setFontStrikeOut(on)
        elif style == "tt":
            cf.setFontFixedPitch(on)
            cf.setFontFamilies(MONO_FAMILIES if on else list(self._default_families))

    def _format_for(self, styles) -> QTextCharFormat:
        cf = QTextCharFormat()
        for st in fmt.STYLES:
            self._set_style(cf, st, st in styles)
        return cf

    # ---- stored text <-> document
    def runs(self) -> list:
        runs, doc = [], self.document()
        block = doc.begin()
        first = True
        while block.isValid():
            if not first:
                runs.append(("\n", ()))
            first = False
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    text = frag.text().replace("\u2028", "\n").replace("\ufffc", "")
                    runs.append((text, _styles_of(frag.charFormat())))
                it += 1
            block = block.next()
        return runs

    def stored_text(self) -> str:
        return fmt.runs_to_stored(self.runs())

    def set_stored_text(self, stored: str) -> None:
        self.clear()
        if not fmt.is_formatted(stored):
            self.setPlainText(stored or "")
            self._reset_typing_format()
            return
        cur = QTextCursor(self.document())
        for text, styles in fmt.stored_to_runs(stored):
            cur.insertText(text, self._format_for(styles))
        self.setTextCursor(cur)
        self.moveCursor(QTextCursor.End)
        self._reset_typing_format()

    def insert_plain(self, text: str) -> None:
        """Insert literal text at the cursor (used by '+ First name')."""
        self.insertPlainText(text)
        self.setFocus()

    def insert_emoji(self, emoji: str) -> None:
        """Insert an emoji at the cursor (replacing the selection), keeping the current formatting."""
        cur = self.textCursor()
        cur.insertText(emoji, self.currentCharFormat() if not cur.hasSelection() else cur.charFormat())
        self.setTextCursor(cur)

    def keyPressEvent(self, e) -> None:  # noqa: N802
        if QKeySequence(e.keyCombination()) == QKeySequence("Ctrl+Shift+M"):
            self.toggle_style("tt")
            return
        super().keyPressEvent(e)

    # ---- formatting actions
    def _merge(self, cf: QTextCharFormat) -> None:
        cur = self.textCursor()
        if cur.hasSelection():
            cur.mergeCharFormat(cf)
        self.mergeCurrentCharFormat(cf)
        self.setFocus()

    def toggle_style(self, style: str) -> None:
        on = style not in _styles_of(self.currentCharFormat())
        cf = QTextCharFormat()
        self._set_style(cf, style, on)
        self._merge(cf)

    # ---- Unicode fonts
    def _selection_or_document(self) -> QTextCursor:
        cur = self.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.Document)
        return cur

    def apply_font(self, font: str) -> None:
        """Restyle the selected text (or the whole message) with a Unicode font. Keeps bold etc.

        Works fragment by fragment so every piece keeps its own formatting. {first_name} is never changed,
        even when the selection cuts through it (the placeholder is kept whole and left alone).
        Qt positions count UTF-16 units, so positions are converted explicitly (styled letters and most
        emoji take 2 units).
        """
        import re
        rng = self._selection_or_document()
        a, b = rng.selectionStart(), rng.selectionEnd()
        if a == b:
            return
        doc = self.document()
        # map Qt (UTF-16) positions <-> Python string indices
        chars: list[str] = []
        q2p: dict[int, int] = {}
        block = doc.begin()
        first = True
        u = 0
        while block.isValid():
            if not first:
                q2p[u] = len(chars); chars.append("\n"); u += 1
            first = False
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    for ch in frag.text():
                        q2p[u] = len(chars); chars.append(ch)
                        u += 2 if ord(ch) > 0xFFFF else 1
                it += 1
            block = block.next()
        q2p[u] = len(chars)
        p2q = {p: q for q, p in q2p.items()}
        plain = "".join(chars)
        pa, pb = q2p.get(a), q2p.get(b)
        if pa is None or pb is None:
            return
        for m in re.finditer(r"\{(first_name|name)\}", plain):
            if m.start() < pa < m.end():
                pa = m.start()
            if m.start() < pb < m.end():
                pb = m.end()
        a, b = p2q[pa], p2q[pb]

        pieces = []   # (qt_start, qt_end, char_format)
        block = doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    s0, e0 = frag.position(), frag.position() + frag.length()
                    s2, e2 = max(s0, a), min(e0, b)
                    if s2 < e2:
                        pieces.append((s2, e2, frag.charFormat()))
                it += 1
            block = block.next()
        edit = QTextCursor(doc)
        edit.beginEditBlock()
        for s0, e0, cf in reversed(pieces):     # edit from the end so earlier positions stay valid
            c = QTextCursor(doc)
            c.setPosition(s0)
            c.setPosition(e0, QTextCursor.KeepAnchor)
            text = c.selectedText().replace("\u2029", "\n")
            new = ufonts.apply_font(text, font)
            if new != text:
                c.insertText(new, cf)
        edit.endEditBlock()
        new_len = len(ufonts.apply_font(plain[pa:pb], font).encode("utf-16-le")) // 2
        sel = QTextCursor(doc)
        sel.setPosition(a)
        sel.setPosition(min(a + new_len, doc.characterCount() - 1), QTextCursor.KeepAnchor)
        self.setTextCursor(sel)
        self.setFocus()

    def clear_formatting(self) -> None:
        """Remove bold/italic/underline/strikethrough/monospace AND Unicode font styling
        (from the selected text, or from the whole message)."""
        cur = self.textCursor()
        had_sel = cur.hasSelection()
        plain = self._format_for(())
        if had_sel:
            cur.setCharFormat(plain)
        elif not self.document().isEmpty():
            cur.select(QTextCursor.Document)
            cur.setCharFormat(plain)
        self.setCurrentCharFormat(plain)
        if ufonts.has_styled(self.document().toPlainText()):
            self.apply_font("normal")
            if not had_sel:
                c = self.textCursor()
                c.clearSelection()
                c.movePosition(QTextCursor.End)
                self.setTextCursor(c)
        self.setFocus()

    def _reset_typing_format(self) -> None:
        self.setCurrentCharFormat(self._format_for(()))

    def clear(self) -> None:  # also reset bold/italic typing mode
        super().clear()
        self._reset_typing_format()


class EmojiPopup(QMenu):
    """Compact categorized emoji picker. Stays open so several emoji can be inserted in a row."""

    def __init__(self, editor: MessageEditor, parent=None):
        super().__init__(parent)
        self.editor = editor
        self.setObjectName("emoji_popup")
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        self.tabs = QTabWidget()
        self.buttons: list[QToolButton] = []
        for title, emojis in EMOJI_CATEGORIES:
            page = QWidget()
            grid = QGridLayout(page)
            grid.setContentsMargins(4, 4, 4, 4)
            grid.setSpacing(2)
            for i, emo in enumerate(emojis):
                b = QToolButton()
                b.setText(emo)
                b.setToolTip(emo)
                b.setFixedSize(32, 32)
                b.setFocusPolicy(Qt.NoFocus)
                b.setStyleSheet("QToolButton { font-size: 15pt; border: none; background: transparent; }"
                                "QToolButton:hover { background: #d9eefb; border-radius: 4px; }")
                b.clicked.connect(lambda _=False, e=emo: self.editor.insert_emoji(e))
                grid.addWidget(b, i // EMOJI_COLUMNS, i % EMOJI_COLUMNS)
                self.buttons.append(b)
            self.tabs.addTab(page, title.replace("&", "&&"))
        lay.addWidget(self.tabs)
        hint = QLabel("Click an emoji to add it at the cursor. Click outside to close.")
        hint.setObjectName("hint")
        lay.addWidget(hint)
        act = QWidgetAction(self)
        act.setDefaultWidget(panel)
        self.addAction(act)


class FormattingToolbar(QWidget):
    """[Bold] [Italic] [Underline] [Strikethrough] [Monospace] [Font ▾] [😊 Emoji]   [Clear formatting]."""

    def __init__(self, editor: MessageEditor, parent=None):
        super().__init__(parent)
        self.editor = editor
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.buttons: dict[str, QPushButton] = {}
        for style in fmt.STYLES:
            b = QPushButton(_LABELS[style])
            b.setObjectName(f"fmt_{style}")
            b.setCheckable(True)
            b.setFocusPolicy(Qt.NoFocus)       # keep the text selection while clicking
            b.setToolTip(_TIPS[style])
            b.setStyleSheet(f"QPushButton {{ {_BUTTON_STYLE[style]} padding: 4px 8px; }}"
                            "QPushButton:checked { background: #cfeafb; border: 1px solid #2AABEE; }")
            b.clicked.connect(lambda _=False, s=style: editor.toggle_style(s))
            lay.addWidget(b)
            self.buttons[style] = b

        self.font_btn = QToolButton()
        self.font_btn.setObjectName("fmt_font")
        self.font_btn.setText("Font ▾")
        self.font_btn.setFocusPolicy(Qt.NoFocus)
        self.font_btn.setPopupMode(QToolButton.InstantPopup)
        self.font_btn.setToolTip("Change the look of the selected text (or the whole message) with styled "
                                "letters that show in Telegram. {first_name} is never changed.")
        self.font_btn.setStyleSheet("QToolButton { padding: 4px 8px; } QToolButton::menu-indicator { image: none; }")
        self.font_menu = QMenu(self.font_btn)
        self.font_actions = {}
        for key, label in ufonts.FONTS:
            a = self.font_menu.addAction(ufonts.sample(key))
            a.setObjectName(f"font_{key}")
            a.triggered.connect(lambda _=False, k=key: editor.apply_font(k))
            self.font_actions[key] = a
        self.font_btn.setMenu(self.font_menu)
        lay.addWidget(self.font_btn)

        self.emoji_btn = QToolButton()
        self.emoji_btn.setObjectName("fmt_emoji")
        self.emoji_btn.setText("😊 Emoji")
        self.emoji_btn.setFocusPolicy(Qt.NoFocus)
        self.emoji_btn.setPopupMode(QToolButton.InstantPopup)
        self.emoji_btn.setToolTip("Add an emoji at the cursor.")
        self.emoji_btn.setStyleSheet("QToolButton { padding: 4px 8px; } QToolButton::menu-indicator { image: none; }")
        self.emoji_popup = EmojiPopup(editor, self.emoji_btn)
        self.emoji_btn.setMenu(self.emoji_popup)
        lay.addWidget(self.emoji_btn)

        self.clear_btn = QPushButton("Clear formatting")
        self.clear_btn.setObjectName("fmt_clear")
        self.clear_btn.setFocusPolicy(Qt.NoFocus)
        self.clear_btn.setToolTip("Remove bold, italic, underline, strikethrough, monospace and Font styling "
                                  "(from the selected text, or from the whole message).")
        self.clear_btn.setStyleSheet("QPushButton { padding: 4px 8px; }")
        self.clear_btn.clicked.connect(editor.clear_formatting)
        lay.addStretch(1)
        lay.addWidget(self.clear_btn)
        editor.currentCharFormatChanged.connect(lambda _cf: self.sync())
        editor.cursorPositionChanged.connect(self.sync)
        self.sync()

    def sync(self) -> None:
        st = _styles_of(self.editor.currentCharFormat())
        for style, b in self.buttons.items():
            b.setChecked(style in st)


def editor_with_toolbar(editor: MessageEditor) -> tuple[QWidget, FormattingToolbar]:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    bar = FormattingToolbar(editor)
    lay.addWidget(bar)
    lay.addWidget(editor, 1)
    return box, bar
