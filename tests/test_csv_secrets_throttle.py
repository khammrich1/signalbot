import csv
import random

from tgbroadcast.csv_io import FIELDS, backup_network, export_csv, import_csv
from tgbroadcast.secrets_store import MemoryKeyring, SecretStore
from tgbroadcast.storage import STATUS_OPTED_OUT, STATUS_SUBSCRIBED, Storage
from tgbroadcast.throttle import Throttle, ThrottlePolicy


def test_export_import_roundtrip(storage, people, tmp_path):
    storage.update_contact_details(people["Ann"], email="ann@example.com", other_contact="Signal: ann")
    p = tmp_path / "out.csv"
    assert export_csv(storage, p) == 6
    rows = list(csv.DictReader(open(p, encoding="utf-8-sig")))
    assert list(rows[0].keys()) == FIELDS
    ann = next(r for r in rows if r["first_name"] == "Ann")
    assert ann["telegram_username"] == "@ann_u" and ann["email"] == "ann@example.com"
    assert ann["consent_source"] == "said yes in chat 11/20"

    fresh = Storage(tmp_path / "fresh.db")
    res = import_csv(fresh, p)
    assert res.added == 6 and res.subscribed == 3 and res.opted_out == 1 and not res.errors
    st = {c.first_name: c.status for c in fresh.list_contacts()}
    assert st["Ann"] == STATUS_SUBSCRIBED and st["Fay"] == STATUS_OPTED_OUT and st["Dan"] == "none"
    # re-import merges, does not duplicate
    res2 = import_csv(fresh, p)
    assert res2.added == 0 and res2.updated == 6
    assert len(fresh.list_contacts()) == 6


def test_import_subscribed_without_source_is_not_consent(storage, tmp_path):
    p = tmp_path / "in.csv"
    p.write_text("first_name,telegram_username,status\nNew,@newbie,subscribed\nX,,subscribed\n", encoding="utf-8")
    res = import_csv(storage, p)
    assert res.added == 1 and res.subscribed == 0 and len(res.errors) == 2
    assert storage.find_contact(username="newbie").status == "none"
    res = import_csv(storage, p, default_source="Paper sign-up sheet 2026-11")
    assert res.subscribed == 1


def test_import_never_undoes_opt_out(storage, people, tmp_path):
    p = tmp_path / "in.csv"
    p.write_text("telegram_username,status,consent_source\n@fay_u,subscribed,old list\n", encoding="utf-8")
    import_csv(storage, p)
    assert storage.get_contact(people["Fay"]).status == STATUS_OPTED_OUT


def test_backup_network(storage, people, tmp_path):
    path = backup_network(storage, tmp_path / "bk")
    assert path.exists() and storage.get_setting("last_backup_at")


def test_secret_store_chunking():
    s = SecretStore(backend=MemoryKeyring())
    long = "x" * 2500 + "end"
    s.set("session", long)
    assert s.get("session") == long
    s.set("session", "short")
    assert s.get("session") == "short"
    s.delete("session")
    assert s.get("session") is None


def test_throttle_bounds_and_rests():
    p = ThrottlePolicy(min_delay=10, max_delay=20, rest_every=5, rest_min=300, rest_max=600, daily_cap=50)
    t = Throttle(p, rng=random.Random(1))
    delays = [t.delay_after_send() for _ in range(20)]
    for i, d in enumerate(delays, start=1):
        if i % 5 == 0:
            assert 300 <= d <= 600
        else:
            assert 10 <= d <= 20
    assert len(set(round(d, 3) for d in delays)) > 15  # jitter, not fixed


def test_throttle_estimates():
    p = ThrottlePolicy(min_delay=12, max_delay=35, rest_every=25, rest_min=240, rest_max=480, daily_cap=250)
    t = Throttle(p)
    assert t.estimate_days(400) == 2
    assert t.estimate_days(100, sent_today=240) == 2
    assert t.remaining_today(260) == 0
    secs = t.estimate_seconds(250)
    assert 2 * 3600 < secs < 3 * 3600  # a full day's batch is spread over a couple of hours


def test_policy_sanitizes():
    p = ThrottlePolicy(min_delay=0, max_delay=-5, daily_cap=0)
    assert p.min_delay >= 1 and p.max_delay >= p.min_delay and p.daily_cap >= 1


def test_policy_from_settings(storage):
    # v1.1.3: automatic pacing is the default (20 invites a day spread over 8 hours)
    p = ThrottlePolicy.from_settings(storage, "invite")
    assert p.daily_cap == 20 and p.min_delay >= 90
    storage.set_setting("invite_pacing_mode", "manual")      # the old manual fields still work
    storage.set_setting("invite_min_delay", 45)
    storage.set_setting("invite_daily_cap", 30)
    p = ThrottlePolicy.from_settings(storage, "invite")
    assert p.daily_cap == 30 and p.min_delay == 45
