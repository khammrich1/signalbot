"""v1.1.4: 'Send over (hours)' goes up to 24 (was 16)."""
import os

import pytest

from tgbroadcast import pacing
from tgbroadcast.storage import KIND_ANNOUNCEMENT, KIND_INVITE, Storage
from tgbroadcast.throttle import Throttle, ThrottlePolicy, approx_duration, estimate_label


def test_window_range_is_1_to_24_default_8():
    assert (pacing.MIN_WINDOW_HOURS, pacing.MAX_WINDOW_HOURS, pacing.DEFAULT_WINDOW_HOURS) == (1, 24, 8)


def test_24_hours_is_allowed_and_more_than_24_is_clamped():
    for h in (16, 17, 20, 24):
        assert pacing.clamp_window(h) == h
        assert pacing.plan(40, h).window_hours == h
    for h in (25, 30, 48, 99, 1000):
        assert pacing.clamp_window(h) == 24
        assert pacing.plan(40, h).window_hours == 24
    assert pacing.clamp_window(0) == 1 and pacing.clamp_window(-3) == 1
    assert pacing.clamp_window("x") == 8 and pacing.clamp_window(None) == 8


def test_40_a_day_over_24_hours():
    p = pacing.plan(40, 24)
    assert p.count == 40 and not p.clamped and p.window_hours == 24
    assert p.total_seconds == pytest.approx(24 * 3600, rel=1e-6)
    assert p.avg_gap / 60 == pytest.approx(36, abs=1.5)                  # about every 36 min on average
    assert p.readout() == "About 1 message every 26–44 min, break every 20, done in ~24 hr"
    assert p.min_delay >= pacing.MIN_GAP_SECONDS
    assert p.min_delay == round(p.avg_gap * 0.75) and p.rest_every == 20


def test_24_hour_plans_fit_the_window_and_respect_the_floor():
    for n in (2, 10, 20, 40, 100, 300, 657):
        p = pacing.plan(n, 24)
        assert p.count == n and not p.clamped
        assert p.min_delay >= 90
        assert p.total_seconds == pytest.approx(24 * 3600, rel=1e-6)
    big = pacing.plan(5000, 24)
    assert big.clamped and big.count == pacing.max_messages_for(24) == 657 and "24 hr" in big.warning
    assert pacing.max_messages_for(24) > pacing.max_messages_for(16) > pacing.max_messages_for(8)


def test_estimates_use_24_hours(storage):
    storage.set_setting("announce_window_hours", 24)
    pol = ThrottlePolicy.from_settings(storage, KIND_ANNOUNCEMENT)
    assert pol.daily_cap == 40 and pol.min_delay >= 90
    assert estimate_label(pol, 40) == "Estimated send time: ~24 hr (40 selected)"
    assert approx_duration(Throttle(pol).estimate_seconds(40)) == "24 hr"
    over = estimate_label(pol, 100)
    assert "40/day limit" in over and "3 days" in over


def test_stored_window_is_clamped_when_settings_load(tmp_path):
    path = tmp_path / "w.db"
    s = Storage(path)
    s.set_setting("announce_window_hours", 24)
    s.set_setting("invite_window_hours", 48)
    s.close()
    s = Storage(path)                                   # reopen = settings load
    try:
        assert s.get_int("announce_window_hours") == 24   # 24 is kept
        assert s.get_int("invite_window_hours") == 24     # 48 is brought down to 24
        s.set_setting("announce_window_hours", 0)
        s._clamp_window_settings()
        assert s.get_int("announce_window_hours") == 1
        s.set_setting("announce_window_hours", "junk")
        s._clamp_window_settings()
        assert s.get_int("announce_window_hours") == 8
        # a stored value above the limit never leaks into the policy either
        s.set_setting("invite_window_hours", 99)
        assert ThrottlePolicy.from_settings(s, KIND_INVITE).min_delay == pacing.plan(20, 24).min_delay
    finally:
        s.close()


def test_version_is_1_1_4():
    from tgbroadcast import __version__
    assert __version__ == "1.1.4"
