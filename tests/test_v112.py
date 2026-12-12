"""v1.1.2: emoji picker, Monospace, Unicode Font menu, send-time estimates, History row selection."""
import asyncio
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tgbroadcast import formatting as fmt  # noqa: E402
from tgbroadcast import unicode_fonts as uf  # noqa: E402
from tgbroadcast.throttle import (ThrottlePolicy, approx_duration, estimate_label,  # noqa: E402
                                  remaining_label)

P = fmt.FORMAT_PREFIX


# ------------------------------------------------------------------ Unicode fonts
def test_font_samples_match_requested_styles():
    got = {k: uf.apply_font("ABC", k) for k, _ in uf.FONTS}
    assert got == {"normal": "ABC", "serif_bold": "𝐀𝐁𝐂", "serif_italic": "𝐴𝐵𝐶", "sans_bold": "𝗔𝗕𝗖",
                   "script": "𝓐𝓑𝓒", "small_caps": "ᴀʙᴄ", "double_struck": "𝔸𝔹ℂ"}


def test_every_font_round_trips_back_to_normal():
    src = "Hello World xyz 0123456789!? 😀"
    for k, _ in uf.FONTS:
        styled = uf.apply_font(src, k)
        if k == "small_caps":
            assert uf.unstyle(styled) == src.lower()      # small caps has no upper/lower distinction
        else:
            assert uf.unstyle(styled) == src, k
        assert uf.apply_font(styled, "normal") == uf.unstyle(styled)


def test_switching_fonts_does_not_stack_styles():
    a = uf.apply_font("Sale", "script")
    assert uf.apply_font(a, "sans_bold") == uf.apply_font("Sale", "sans_bold")


def test_double_struck_and_italic_letter_exceptions():
    assert uf.apply_font("CHNPQRZ", "double_struck") == "ℂℍℕℙℚℝℤ"
    assert uf.apply_font("h", "serif_italic") == "ℎ"
    assert uf.unstyle("ℂℍℕℙℚℝℤℎ") == "CHNPQRZh"


def test_placeholders_are_never_mangled():
    for k, _ in uf.FONTS:
        out = uf.apply_font("Hi {first_name}, from {name}!", k)
        assert "{first_name}" in out and "{name}" in out, (k, out)


def test_digits_only_styled_where_the_alphabet_has_digits():
    assert uf.apply_font("20", "serif_bold") == "𝟐𝟎"
    assert uf.apply_font("20", "script") == "20"
    assert uf.unstyle("𝟐𝟎𝟙𝟚") == "2012"


def test_unknown_font_raises():
    with pytest.raises(ValueError):
        uf.apply_font("x", "comic")


# ------------------------------------------------------------------ monospace stored format + entities
def test_monospace_round_trips_in_stored_format():
    st = fmt.runs_to_stored([("Code: ", ()), ("SAVE20", ("tt",)), (" now", ("b", "tt"))])
    assert st == P + "Code: <tt>SAVE20</tt><b><tt> now</tt></b>"
    plain, spans = fmt.to_plain_and_spans(st)
    assert plain == "Code: SAVE20 now"
    assert ("tt", 6, 10) in spans and ("b", 13, 3) in spans   # leading space of " now" is not formatted
    assert "<tt" in fmt.to_display_html(st)


def test_monospace_offsets_are_utf16_with_emoji():
    st = fmt.runs_to_stored([("🎉🔥 ", ()), ("CODE", ("tt",)), (" 😀", ())])
    plain, spans = fmt.to_plain_and_spans(st)
    assert plain == "🎉🔥 CODE 😀"
    # each emoji outside the BMP is 2 UTF-16 units: 2 + 2 + 1 = 5
    assert spans == [("tt", 5, 4)]
    u = plain.encode("utf-16-le")
    assert u[5 * 2:(5 + 4) * 2].decode("utf-16-le") == "CODE"


def test_monospace_placeholder_keeps_style_after_render():
    from tgbroadcast.sender import render
    st = fmt.runs_to_stored([("Hi ", ()), ("{first_name}", ("tt",))])
    rendered = fmt.render_stored(st, "Ann😀", "Ann😀")
    assert fmt.to_plain_and_spans(rendered) == ("Hi Ann😀", [("tt", 3, 5)])
    assert render


def test_telegram_service_maps_monospace_to_message_entity_code():
    from telethon import types
    from tgbroadcast.telegram_service import _formatting_entities
    st = fmt.runs_to_stored([("😀 ", ()), ("SAVE20", ("tt",)), (" ", ()), ("bold", ("b",))])
    plain, ents = _formatting_entities(st)
    assert plain == "😀 SAVE20 bold"
    code = [e for e in ents if isinstance(e, types.MessageEntityCode)]
    assert len(code) == 1 and (code[0].offset, code[0].length) == (3, 6)
    assert any(isinstance(e, types.MessageEntityBold) and e.offset == 10 for e in ents)


# ------------------------------------------------------------------ estimates
def _pol(**kw):
    base = dict(min_delay=30, max_delay=30, rest_every=0, rest_min=0, rest_max=0, daily_cap=250)
    base.update(kw)
    return ThrottlePolicy(**base)


def test_estimate_label_none_selected():
    assert estimate_label(_pol(), 0) == "Estimated send time: —"


def test_estimate_label_within_daily_cap():
    # 25 messages, 24 gaps of 35 s = 840 s = 14 min
    assert estimate_label(_pol(min_delay=35, max_delay=35), 25) == "Estimated send time: ~14 min (25 selected)"


def test_estimate_label_over_daily_cap_shows_today_and_days():
    txt = estimate_label(_pol(min_delay=26, max_delay=26, daily_cap=250), 350)
    assert txt == "Estimated send time: ~1 hr 48 min today, ~2 days total (350 selected, 250/day limit)"
    txt2 = estimate_label(_pol(min_delay=26, max_delay=26, daily_cap=250), 3, selected_word="queued")
    assert txt2.endswith("(3 queued)")


def test_estimate_label_when_todays_limit_already_used():
    txt = estimate_label(_pol(daily_cap=100), 10, sent_today=100)
    assert txt.startswith("Estimated send time: today's limit of 100 is already used, ~2 days total")


def test_estimate_respects_already_sent_today():
    # 60 selected, 50 already sent today, cap 100 -> 50 today + 10 tomorrow = 2 days
    assert "~2 days total" in estimate_label(_pol(daily_cap=100), 60, sent_today=50)


def test_approx_duration():
    assert approx_duration(20) == "less than a minute"
    assert approx_duration(0) == "less than a minute"
    assert approx_duration(840) == "14 min"
    assert approx_duration(6600) == "1 hr 50 min"
    assert approx_duration(7200) == "2 hr"


def test_remaining_label():
    p = _pol(min_delay=60, max_delay=60)
    assert remaining_label(p, 0) == "Est. time remaining: —"
    assert remaining_label(p, 10) == "Est. time remaining: ~10 min"
    assert remaining_label(p, 10, paused=True) == "Est. time remaining: ~10 min (paused)"
    assert remaining_label(p, 10, current_wait=60) == "Est. time remaining: ~11 min"
    over = remaining_label(_pol(min_delay=26, max_delay=26), 300)
    assert "today" in over and "~2 days total" in over and "250/day limit" in over
