"""Formatting buttons: stored format, safe conversion, Telegram entities, special characters."""
import asyncio
from types import SimpleNamespace

import pytest
from telethon import types

from tgbroadcast import formatting as fmt
from tgbroadcast.secrets_store import MemoryKeyring, SecretStore
from tgbroadcast.sender import render
from tgbroadcast.storage import Contact
from tgbroadcast.telegram_service import TelegramService

P = fmt.FORMAT_PREFIX


def stored(*runs):
    return fmt.runs_to_stored(list(runs))


def run(c):
    return asyncio.run(c)


# ------------------------------------------------------------------ stored format
def test_plain_text_is_stored_exactly_as_typed():
    for t in ["Hello", "<b>not bold</b> & <i>x</i>", "**sale** __x__ `code`", "a < b > c & d",
              "Tom_and_Jerry *star* $5 50%", "<bfmt>looks like marker", "", "line1\nline2\n"]:
        assert stored((t, ())) == t
        assert not fmt.is_formatted(stored((t, ())))
        assert fmt.plain_text(t) == t
        assert fmt.to_plain_and_spans(t) == (t, [])
        assert fmt.to_display_html(t) == t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") \
            .replace("\n", "<br>")


def test_each_style_round_trips():
    for s in fmt.STYLES:
        st = stored(("Hi ", ()), ("sale", (s,)), ("!", ()))
        assert st == f"{P}Hi <{s}>sale</{s}>!"
        assert fmt.plain_text(st) == "Hi sale!"
        assert fmt.to_plain_and_spans(st) == ("Hi sale!", [(s, 3, 4)])
        assert fmt.stored_to_runs(st) == [("Hi ", ()), ("sale", (s,)), ("!", ())]


def test_combined_and_nested_styles_and_line_breaks():
    st = stored(("Big ", ("b",)), ("deal", ("b", "i")), ("\nnext", ("u", "s")))
    assert fmt.plain_text(st) == "Big deal\nnext"
    plain, spans = fmt.to_plain_and_spans(st)
    assert plain == "Big deal\nnext"
    assert ("b", 0, 8) in spans and ("i", 4, 4) in spans
    assert ("u", 9, 4) in spans and ("s", 9, 4) in spans
    assert fmt.to_display_html(st) == "<b>Big <i>deal</i></b><u><s><br>next</s></u>"
    st2 = stored(("Big ", ("b",)), ("deal\n", ("b", "i")), ("next", ()))
    assert fmt.to_display_html(st2) == "<b>Big <i>deal<br></i></b>next"


def test_literal_markup_inside_formatted_message_is_escaped():
    st = stored(("<b>x</b> & ", ("b",)), ("<3 *y* _z_", ()))
    assert "&lt;b&gt;x&lt;/b&gt; &amp;" in st
    assert fmt.plain_text(st) == "<b>x</b> & <3 *y* _z_"
    assert fmt.to_display_html(st) == "<b>&lt;b&gt;x&lt;/b&gt; &amp; </b>&lt;3 *y* _z_"


def test_invisible_marker_typed_or_pasted_cannot_fake_formatting():
    t = fmt.FORMAT_MARK + "<bfmt><b>hi</b>"
    st = stored((t, ()))
    assert st == "<bfmt><b>hi</b>" and not fmt.is_formatted(st)


def test_utf16_offsets_for_emoji():
    st = stored(("🎉🎉 ", ()), ("sale", ("b",)))
    plain, spans = fmt.to_plain_and_spans(st)
    assert plain == "🎉🎉 sale"
    assert spans == [("b", 5, 4)]          # two emoji = 4 UTF-16 units + space


def test_whitespace_trimmed_from_span_edges():
    st = stored(("a", ()), (" bold \n", ("b",)), ("b", ()))
    assert fmt.to_plain_and_spans(st) == ("a bold \nb", [("b", 2, 4)])


# ------------------------------------------------------------------ placeholders
def _contact(storage, first, last=""):
    return storage.get_contact(storage.upsert_telegram_contact(4242, first, last))


def test_first_name_with_special_chars_plain_message_unchanged(storage):
    c = _contact(storage, "A&B <C>")
    assert render("Hi {first_name}, 5 < 6 & 7 > 3 **x**", c) == "Hi A&B <C>, 5 < 6 & 7 > 3 **x**"


def test_first_name_with_special_chars_in_formatted_message_is_literal(storage):
    c = _contact(storage, "<b>Ann</b> & Co")
    st = stored(("Hi ", ()), ("{first_name}", ("b",)), (", <i>sale</i> & more", ()))
    out = render(st, c)
    plain, spans = fmt.to_plain_and_spans(out)
    assert plain == "Hi <b>Ann</b> & Co, <i>sale</i> & more"
    assert spans == [("b", 3, len("<b>Ann</b> & Co"))]
    assert fmt.to_display_html(out) == "Hi <b>&lt;b&gt;Ann&lt;/b&gt; &amp; Co</b>, &lt;i&gt;sale&lt;/i&gt; &amp; more"


def test_footer_appended_to_formatted_message_stays_plain():
    st = stored(("Sale", ("b",))) + "\n\nReply STOP to unsubscribe."
    plain, spans = fmt.to_plain_and_spans(st)
    assert plain == "Sale\n\nReply STOP to unsubscribe."
    assert spans == [("b", 0, 4)]


# ------------------------------------------------------------------ Telegram service
class FakeTelethon:
    def __init__(self):
        self.calls = []
        self.parse_mode = None

    async def get_input_entity(self, ident):
        return ("peer", ident)

    async def send_message(self, peer, text, **kw):
        self.calls.append(("msg", text, kw))
        return SimpleNamespace(id=len(self.calls))

    async def send_file(self, peer, path, caption=None, **kw):
        self.calls.append(("file", caption, kw))
        return SimpleNamespace(id=len(self.calls))


@pytest.fixture
def svc(storage):
    s = TelegramService(storage, SecretStore(backend=MemoryKeyring()), worker=SimpleNamespace())
    s.client = FakeTelethon()
    return s


def _c(storage):
    return storage.get_contact(storage.upsert_telegram_contact(77, "Ann"))


SPECIAL = "Price < $5 & > $1 **bold?** _x_ <b>tag</b> Tom_Jerry 50%"


def test_plain_messages_sent_exactly_as_before(svc, storage, tmp_path):
    c = _c(storage)
    f = tmp_path / "a.jpg"; f.write_bytes(b"x")
    run(svc.send(c, SPECIAL))
    run(svc.send(c, SPECIAL, str(f), "image"))
    assert svc.client.calls[0] == ("msg", SPECIAL, {"link_preview": True})
    assert svc.client.calls[1] == ("file", SPECIAL, {})


def _ents(kw):
    return [(type(e).__name__, e.offset, e.length) for e in kw.get("formatting_entities", [])]


def test_formatted_message_sent_as_plain_text_plus_entities(svc, storage):
    c = _c(storage)
    st = stored(("Hi ", ()), ("Ann", ("b",)), (", ", ()), ("sale", ("i",)), (" ", ()), ("old", ("s",)),
                (" ", ()), ("new", ("u",)), (" <3 & <b>", ()))
    run(svc.send(c, st))
    kind, text, kw = svc.client.calls[0]
    assert text == "Hi Ann, sale old new <3 & <b>"
    assert kw["link_preview"] is True
    assert _ents(kw) == [("MessageEntityBold", 3, 3), ("MessageEntityItalic", 8, 4),
                         ("MessageEntityStrike", 13, 3), ("MessageEntityUnderline", 17, 3)]
    assert svc.client.parse_mode is None


def test_formatted_caption_and_long_caption(svc, storage, tmp_path):
    c = _c(storage)
    f = tmp_path / "a.jpg"; f.write_bytes(b"x")
    st = stored(("Sale", ("b",)), (" today", ()))
    run(svc.send(c, st, str(f), "image"))
    assert svc.client.calls[0][0:2] == ("file", "Sale today")
    assert _ents(svc.client.calls[0][2]) == [("MessageEntityBold", 0, 4)]
    long = stored(("Sale", ("b",)), (" " + "x" * 1100, ()))
    run(svc.send(c, long, str(f), "image"))
    assert svc.client.calls[1][0:2] == ("file", None)          # photo alone
    assert svc.client.calls[2][0] == "msg" and svc.client.calls[2][1].startswith("Sale xxx")
    assert _ents(svc.client.calls[2][2]) == [("MessageEntityBold", 0, 4)]


def test_entities_are_accepted_by_telethon_types():
    st = stored(("🎉", ()), ("bold", ("b", "i", "u", "s")))
    plain, spans = fmt.to_plain_and_spans(st)
    assert len(spans) == 4 and all(off == 2 for _, off, _ in spans)


# ------------------------------------------------------------------ demo service
def test_demo_service_records_plain_text_and_spans(storage):
    from tgbroadcast.demo_service import DemoTelegramService
    d = DemoTelegramService(storage, fail_rate=0.0)
    c = _c(storage)
    st = stored(("Hi ", ()), ("<b>x</b>", ("b",)))
    run(d.send(c, st))
    run(d.send(c, SPECIAL))
    assert d.sent == [(c.id, "Hi <b>x</b>"), (c.id, SPECIAL)]
    assert d.sent_formatting == [[("b", 3, 8)], []]
