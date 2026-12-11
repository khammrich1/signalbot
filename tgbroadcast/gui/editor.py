"""Message box with formatting buttons (Bold, Italic, Underline, Strikethrough, Clear formatting).

The editor is a rich-text QTextEdit, so formatted text looks formatted while typing, like in Telegram.
`stored_text()` / `set_stored_text()` convert to and from the stored format in `tgbroadcast.formatting`.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QTextEdit, QVBoxLayout, QWidget

from .. import formatting as fmt

_BUTTON_STYLE = {
    "b": "font-weight: bold;",
    "i": "font-style: italic;",
    "u": "text-decoration: underline;",
    "s": "text-decoration: line-through;",
}
_LABELS = {"b": "Bold", "i": "Italic", "u": "Underline", "s": "Strikethrough"}
_TIPS = {
    "b": "Bold (Ctrl+B). Select text first, or click and keep typing.",
    "i": "Italic (Ctrl+I). Select text first, or click and keep typing.",
    "u": "Underline (Ctrl+U). Select text first, or click and keep typing.",
    "s": "Strikethrough. Select text first, or click and keep typing.",
}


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
    return tuple(st)


def _format_for(styles) -> QTextCharFormat:
    cf = QTextCharFormat()
    cf.setFontWeight(QFont.Bold if "b" in styles else QFont.Normal)
    cf.setFontItalic("i" in styles)
    cf.setFontUnderline("u" in styles)
    cf.setFontStrikeOut("s" in styles)
    return cf


class MessageEditor(QTextEdit):
    """Rich-text message box. Plain messages round-trip exactly as typed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptRichText(True)   # pasted bold/italic from a web page or Word is kept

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
            cur.insertText(text, _format_for(styles))
        self.setTextCursor(cur)
        self.moveCursor(QTextCursor.End)
        self._reset_typing_format()

    def insert_plain(self, text: str) -> None:
        """Insert literal text at the cursor (used by '+ First name')."""
        self.insertPlainText(text)
        self.setFocus()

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
        if style == "b":
            cf.setFontWeight(QFont.Bold if on else QFont.Normal)
        elif style == "i":
            cf.setFontItalic(on)
        elif style == "u":
            cf.setFontUnderline(on)
        elif style == "s":
            cf.setFontStrikeOut(on)
        self._merge(cf)

    def clear_formatting(self) -> None:
        cur = self.textCursor()
        plain = _format_for(())
        if cur.hasSelection():
            cur.setCharFormat(plain)
        elif not self.document().isEmpty():
            cur.select(QTextCursor.Document)
            cur.setCharFormat(plain)
        self.setCurrentCharFormat(plain)
        self.setFocus()

    def _reset_typing_format(self) -> None:
        self.setCurrentCharFormat(_format_for(()))

    def clear(self) -> None:  # also reset bold/italic typing mode
        super().clear()
        self._reset_typing_format()


class FormattingToolbar(QWidget):
    """Row of buttons: [Bold] [Italic] [Underline] [Strikethrough]   [Clear formatting]."""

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
            b.setStyleSheet(f"QPushButton {{ {_BUTTON_STYLE[style]} padding: 4px 10px; }}"
                            "QPushButton:checked { background: #cfeafb; border: 1px solid #2AABEE; }")
            b.clicked.connect(lambda _=False, s=style: editor.toggle_style(s))
            lay.addWidget(b)
            self.buttons[style] = b
        self.clear_btn = QPushButton("Clear formatting")
        self.clear_btn.setObjectName("fmt_clear")
        self.clear_btn.setFocusPolicy(Qt.NoFocus)
        self.clear_btn.setToolTip("Remove bold, italic, underline and strikethrough "
                                  "(from the selected text, or from the whole message).")
        self.clear_btn.setStyleSheet("QPushButton { padding: 4px 10px; }")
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
