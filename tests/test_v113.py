"""v1.1.3: automatic pacing math, adaptive daily limit after PEER_FLOOD, cooldown setting and clearing."""
import random
from datetime import date, datetime, timedelta, timezone

import pytest

from tgbroadcast import adaptive, pacing
from tgbroadcast.sender import PeerFlood
from tgbroadcast.storage import KIND_ANNOUNCEMENT, Storage, iso, utcnow
from tgbroadcast.throttle import Throttle, ThrottlePolicy, approx_duration, estimate_label


# ------------------------------------------------------------------ pacing math
def test_readout_example_from_the_brief():
    p = pacing.plan(40, 8)
    assert p.readout() == "About 1 message every 9–15 min, break every 20, done in ~8 hr"
    assert not p.clamped and p.warning == ""


def test_jitter_is_plus_minus_25_percent_of_the_average_gap():
    p = pacing.plan(40, 8)
    assert p.min_delay == round(p.avg_gap * 0.75) and p.max_delay == pytest.approx(p.avg_gap * 1.25, abs=1)
    assert p.rest_min == round(p.avg_gap * 3 * 0.75) and p.rest_max == round(p.avg_gap * 3 * 1.25)


def test_messages_fit_inside_the_window():
    for n, h in [(10, 1), (20, 8), (40, 8), (100, 8), (60, 4), (200, 16), (5, 2)]:
        p = pacing.plan(n, h)
        assert p.count == n and not p.clamped
        assert p.total_seconds == pytest.approx(h * 3600, rel=1e-6)
        pol = ThrottlePolicy.from_plan(p)
        assert Throttle(pol).estimate_seconds(n) == pytest.approx(h * 3600, rel=0.02)
        # a real run with random gaps lands close to the window, never wildly over
        t = Throttle(pol, rng=random.Random(n * h))
        total = sum(t.delay_after_send() for _ in range(n - 1))
        assert 0.8 * h * 3600 <= total <= 1.2 * h * 3600


def test_breaks_every_15_to_20_messages_and_none_for_small_runs():
    assert pacing.plan(15, 8).rest_every == 0
    assert pacing.plan(16, 8).rest_every == 15
    assert pacing.plan(39, 8).rest_every == 15
    assert pacing.plan(40, 8).rest_every == 20
    assert pacing.plan(200, 16).rest_every == 20


def test_safety_floor_is_never_broken_for_any_input():
    for n in list(range(1, 60)) + [100, 150, 200, 250, 400, 1000, 5000]:
        for h in range(1, 17):
            p = pacing.plan(n, h)
            assert p.min_delay >= pacing.MIN_GAP_SECONDS, (n, h)
            assert p.max_delay >= p.min_delay and p.count <= n and p.count >= 1
            t = Throttle(ThrottlePolicy.from_plan(p), rng=random.Random(1))
            for _ in range(200):
                assert t.delay_after_send() >= pacing.MIN_GAP_SECONDS, (n, h)


def test_too_many_messages_are_clamped_with_a_warning():
    p = pacing.plan(250, 8)
    assert p.clamped and p.count < 250 and p.requested == 250
    assert "90-second safety floor" in p.warning and str(p.count) in p.warning
    assert p.min_delay >= 90
    assert p.count == pacing.max_messages_for(8)
    p16 = pacing.plan(1000, 16)
    assert p16.clamped and p16.count == pacing.max_messages_for(16) and p16.count > p.count


def test_window_and_count_are_clamped_to_allowed_ranges():
    assert pacing.plan(10, 0).window_hours == 1
    assert pacing.plan(10, 99).window_hours == 24      # v1.1.4: the limit is 24 hours
    assert pacing.plan(10, "x").window_hours == pacing.DEFAULT_WINDOW_HOURS
    assert pacing.plan(0, 8).count == 1 and pacing.plan(-5, 8).count == 1
    assert pacing.plan(1, 8).readout().startswith("1 message")


def test_estimates_use_the_automatic_values(storage):
    pol = ThrottlePolicy.from_settings(storage, KIND_ANNOUNCEMENT)      # defaults: auto, 40 a day over 8 hours
    assert pol.daily_cap == 40 and pol.min_delay >= 90 and pol.rest_every == 20
    assert estimate_label(pol, 40) == "Estimated send time: ~8 hr (40 selected)"
    assert approx_duration(Throttle(pol).estimate_seconds(40)) == "8 hr"
    storage.set_setting("announce_daily_cap", 10)
    storage.set_setting("announce_window_hours", 2)
    pol2 = ThrottlePolicy.from_settings(storage, KIND_ANNOUNCEMENT)
    assert pol2.daily_cap == 10 and estimate_label(pol2, 10).endswith("~2 hr (10 selected)")


def test_manual_mode_keeps_the_old_fields(storage):
    storage.set_setting("announce_pacing_mode", "manual")
    for k, v in dict(min_delay=30, max_delay=60, rest_every=7, rest_min=100, rest_max=200, daily_cap=33).items():
        storage.set_setting(f"announce_{k}", v)
    pol = ThrottlePolicy.from_settings(storage, KIND_ANNOUNCEMENT)
    assert (pol.min_delay, pol.max_delay, pol.rest_every, pol.rest_min, pol.rest_max, pol.daily_cap) == \
        (30, 60, 7, 100, 200, 33)


# ------------------------------------------------------------------ adaptive limit
_n = [0]


def fake_sent(storage, n, when):
    """n delivered messages on 'when' (creates contacts + one confirmed broadcast)."""
    ids = []
    for _ in range(n):
        _n[0] += 1
        ids.append(storage.upsert_telegram_contact(900000 + _n[0], f"P{_n[0]}", "", f"p{_n[0]}_u", ""))
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, f"msg {_n[0]} {when.isoformat()}", ids, confirmed=True)
    with storage.tx() as c:
        c.execute("UPDATE deliveries SET status='sent', sent_at=? WHERE broadcast_id=?", (iso(when), bid))
    return bid


def noon(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 12).astimezone(timezone.utc)


def today() -> date:
    return adaptive.local_day()


def test_cap_math_halves_with_minimum_10_and_ramps_20_percent():
    assert adaptive.lowered_cap(40, 250) == 20
    assert adaptive.lowered_cap(23, 250) == 11
    assert adaptive.lowered_cap(96, 250) == 48
    assert adaptive.lowered_cap(5, 250) == 10 and adaptive.lowered_cap(0, 250) == 10
    assert adaptive.lowered_cap(40, 15) == 15            # never above the limit already in force
    assert adaptive.raised_cap(20, 100) == 24 and adaptive.raised_cap(10, 100) == 12
    assert adaptive.raised_cap(24, 25) == 25 and adaptive.raised_cap(3, 100) == 4


def test_flood_halves_the_days_deliveries_and_explains_it(storage):
    storage.set_setting("announce_daily_cap", 100)
    fake_sent(storage, 40, utcnow())
    info = adaptive.record_flood(storage)
    assert (info.delivered, info.new_limit) == (40, 20)
    assert info.message == "Telegram flagged the account after 40 today. Daily limit lowered to 20 to protect it."
    assert storage.get_int("adaptive_cap") == 20
    assert adaptive.effective_cap(storage, "announcement") == 20          # was 100
    assert "after 40 on" in storage.get_setting("adaptive_reason")
    text = adaptive.status_text(storage)
    assert "Limit in force now: 20 a day (you set 100)" in text and "3 more clean day(s)" in text
    # lock started with the default 48 hours
    until = storage.peer_flood_lockout()
    assert until and timedelta(hours=47) < until - utcnow() <= timedelta(hours=48)


def test_flood_minimum_is_10_and_second_flood_never_raises(storage):
    storage.set_setting("announce_daily_cap", 100)
    fake_sent(storage, 6, utcnow())
    assert adaptive.record_flood(storage).new_limit == 10
    assert adaptive.record_flood(storage).new_limit == 10
    assert adaptive.effective_cap(storage, "announcement") == 10


def test_flood_with_adaptive_switched_off_keeps_users_limit_but_still_locks(storage):
    storage.set_setting("announce_daily_cap", 100)
    storage.set_setting("adaptive_enabled", 0)
    fake_sent(storage, 40, utcnow())
    info = adaptive.record_flood(storage)
    assert info.new_limit == 0 and "switched off" in info.message
    assert adaptive.effective_cap(storage, "announcement") == 100
    assert storage.peer_flood_lockout() is not None


def test_ramp_after_three_clean_days_20_percent_per_day_up_to_ceiling(storage):
    storage.set_setting("announce_daily_cap", 60)
    fake_sent(storage, 40, utcnow())
    adaptive.record_flood(storage)
    d0 = today()
    assert storage.get_int("adaptive_cap") == 20
    # two clean days: nothing yet
    fake_sent(storage, 3, noon(d0 + timedelta(days=1)))
    fake_sent(storage, 3, noon(d0 + timedelta(days=2)))
    adaptive.update(storage, noon(d0 + timedelta(days=3)))
    assert storage.get_int("adaptive_cap") == 20 and storage.get_int("adaptive_clean_streak") == 2
    # third clean day -> +20%
    fake_sent(storage, 3, noon(d0 + timedelta(days=3)))
    adaptive.update(storage, noon(d0 + timedelta(days=4)))
    assert storage.get_int("adaptive_cap") == 24 and storage.get_int("adaptive_clean_streak") == 3
    adaptive.update(storage, noon(d0 + timedelta(days=4)))                 # idempotent
    assert storage.get_int("adaptive_cap") == 24
    # more clean days
    fake_sent(storage, 3, noon(d0 + timedelta(days=4)))
    adaptive.update(storage, noon(d0 + timedelta(days=5)))
    assert storage.get_int("adaptive_cap") == 29
    # ceiling: never above what the user set (60)
    for i in range(5, 12):
        fake_sent(storage, 3, noon(d0 + timedelta(days=i)))
    adaptive.update(storage, noon(d0 + timedelta(days=12)))
    assert storage.get_int("adaptive_cap") == 0                            # back at the user's own limit
    assert adaptive.effective_cap(storage, "announcement", noon(d0 + timedelta(days=12))) == 60
    assert "Back to your own daily limit of 60" in storage.get_setting("adaptive_reason")


def test_days_without_sending_do_not_count_or_reset_but_a_flood_resets(storage):
    storage.set_setting("announce_daily_cap", 100)
    fake_sent(storage, 40, utcnow())
    adaptive.record_flood(storage)
    d0 = today()
    fake_sent(storage, 2, noon(d0 + timedelta(days=1)))
    fake_sent(storage, 2, noon(d0 + timedelta(days=3)))          # day 2: nothing sent (skipped)
    fake_sent(storage, 2, noon(d0 + timedelta(days=4)))
    adaptive.update(storage, noon(d0 + timedelta(days=5)))
    assert storage.get_int("adaptive_clean_streak") == 3 and storage.get_int("adaptive_cap") == 24
    # a flood on a later day starts over from half of that day's deliveries
    now = noon(d0 + timedelta(days=5))
    fake_sent(storage, 30, now)
    info = adaptive.record_flood(storage, now)
    assert info.new_limit == 15 and storage.get_int("adaptive_clean_streak") == 0


def test_user_can_override_and_switch_off(storage):
    storage.set_setting("announce_daily_cap", 100)
    fake_sent(storage, 40, utcnow())
    adaptive.record_flood(storage)
    adaptive.reset(storage)
    assert adaptive.effective_cap(storage, "announcement") == 100 and storage.get_int("adaptive_cap") == 0
    adaptive.record_flood(storage)
    storage.set_setting("adaptive_enabled", 0)
    assert adaptive.effective_cap(storage, "announcement") == 100
    assert "off" in adaptive.status_text(storage)


def test_effective_limit_feeds_the_pacing_policy(storage):
    storage.set_setting("announce_daily_cap", 100)
    fake_sent(storage, 40, utcnow())
    adaptive.record_flood(storage)
    pol = ThrottlePolicy.from_settings(storage, KIND_ANNOUNCEMENT)
    assert pol.daily_cap == 20 and pol.min_delay > 900          # 20 over 8 hours -> long gaps
    storage.set_setting("announce_pacing_mode", "manual")
    assert ThrottlePolicy.from_settings(storage, KIND_ANNOUNCEMENT).daily_cap == 20


# ------------------------------------------------------------------ cooldown
def test_cooldown_hours_default_48_and_configurable_1_to_72(storage):
    assert adaptive.lock_hours(storage) == 48
    for setting, expect in [(5, 5), (0, 1), (-3, 1), (200, 72), (72, 72)]:
        storage.set_setting("peer_flood_hours", setting)
        assert adaptive.lock_hours(storage) == expect
        until = storage.set_peer_flood_lockout()
        assert timedelta(hours=expect - 1) < until - utcnow() <= timedelta(hours=expect)
    storage.set_setting("peer_flood_hours", "junk")
    assert adaptive.lock_hours(storage) == 48


def test_clear_pause_lifts_the_lock(storage):
    assert storage.clear_peer_flood_lockout() is False
    storage.set_peer_flood_lockout(10)
    assert storage.peer_flood_lockout() is not None
    assert storage.clear_peer_flood_lockout() is True
    assert storage.peer_flood_lockout() is None


def test_sender_uses_configured_cooldown_and_records_the_flood(storage, people):
    import asyncio
    from test_sender import Clock, FakeClient, make_runner
    storage.set_setting("peer_flood_hours", 6)
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"], people["Cat"]],
                                         confirmed=True)
    ev = []
    client = FakeClient({"Bob": [PeerFlood()]})
    assert asyncio.run(make_runner(storage, client, bid, Clock(), ev).run()) == "stopped"
    until = storage.peer_flood_lockout()
    assert timedelta(hours=5) < until - utcnow() <= timedelta(hours=6)
    alert = next(e for e in ev if e["type"] == "alert")["text"]
    assert "after 1 today" in alert and "Daily limit lowered to 10" in alert and "6 hours" in alert
    assert storage.get_int("adaptive_cap") == 10
    assert "Daily limit lowered to 10" in storage.get_broadcast(bid)["status_detail"]


# ------------------------------------------------------------------ migration
def test_settings_migration_new_default_limits_and_seed_from_history(tmp_path):
    s = Storage(tmp_path / "m.db")
    try:
        assert s.get_setting("settings_version") == "3"
        # a database from v1.1.2: old default limits stored, manual pacing values, a recent PEER_FLOOD stop
        for k, v in dict(announce_daily_cap=250, invite_daily_cap=30, announce_min_delay=12, announce_max_delay=35).items():
            s.set_setting(k, v)
        bid = fake_sent(s, 40, utcnow())
        s.set_broadcast_status(bid, "stopped", "Stopped: Telegram limited the account (PEER_FLOOD). Locked for 24 hours")
        s.set_setting("settings_version", 0)
        s._migrate_settings()
        assert s.get_int("announce_daily_cap") == 40 and s.get_int("invite_daily_cap") == 20
        assert s.get_int("announce_min_delay") == 12 and s.get_int("announce_max_delay") == 35     # kept
        assert s.get_setting("announce_pacing_mode") == "auto"
        assert s.get_int("adaptive_cap") == 20                    # flagged after 40 -> half
        assert "after 40 on" in s.get_setting("adaptive_reason")
        # runs once: a later change by the user is kept
        s.set_setting("announce_daily_cap", 250)
        s._migrate_settings()
        assert s.get_int("announce_daily_cap") == 250
    finally:
        s.close()


def test_migration_keeps_custom_limits_and_ignores_old_floods(tmp_path):
    s = Storage(tmp_path / "m2.db")
    try:
        s.set_setting("announce_daily_cap", 120)
        bid = fake_sent(s, 40, utcnow() - timedelta(days=30))
        s.set_broadcast_status(bid, "stopped", "Stopped (PEER_FLOOD)")
        with s.tx() as c:
            c.execute("UPDATE broadcasts SET finished_at=? WHERE id=?", (iso(utcnow() - timedelta(days=30)), bid))
        s.set_setting("settings_version", 0)
        s._migrate_settings()
        assert s.get_int("announce_daily_cap") == 120 and s.get_int("adaptive_cap") == 0
    finally:
        s.close()
