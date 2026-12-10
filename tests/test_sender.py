import asyncio
import random

import pytest

from tgbroadcast.sender import (AccountRestricted, BroadcastRunner, FloodWait, PeerFlood, RecipientError, render)
from tgbroadcast.storage import KIND_ANNOUNCEMENT, KIND_INVITE
from tgbroadcast.throttle import Throttle, ThrottlePolicy


class FakeClient:
    def __init__(self, script=None):
        self.sent = []          # (contact_id, text)
        self.script = script or {}  # contact first_name -> list of exceptions to raise in order

    async def send(self, contact, text, attachment_path, attachment_kind):
        q = self.script.get(contact.first_name)
        if q:
            exc = q.pop(0)
            if exc is not None:
                raise exc
        self.sent.append((contact.id, text))
        return len(self.sent)


class Clock:
    def __init__(self):
        self.slept = 0.0

    async def sleep(self, s):
        self.slept += s
        await asyncio.sleep(0)


def policy(**kw):
    base = dict(min_delay=10, max_delay=20, rest_every=2, rest_min=100, rest_max=200, daily_cap=100,
                max_auto_floodwait=60)
    base.update(kw)
    return ThrottlePolicy(**base)


def make_runner(storage, client, bid, clock, events=None, **kw):
    p = policy(**kw)
    return BroadcastRunner(storage, client, bid, policy=p, throttle=Throttle(p, rng=random.Random(0)),
                           on_event=(events.append if events is not None else None), sleep=clock.sleep, tick=1)


def run(coro):
    return asyncio.run(coro)


def test_sends_to_all_with_throttle_and_render(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "Hi {first_name}!", people.values(), confirmed=True)
    client, clock, ev = FakeClient(), Clock(), []
    status = run(make_runner(storage, client, bid, clock, ev).run())
    assert status == "completed"
    # every open chat except the opted-out one (Fay); no consent needed
    assert [t for _, t in client.sent] == ["Hi Ann!", "Hi Bob!", "Hi Cat!", "Hi Dan!", "Hi Eve!"]
    # 4 gaps: normal(10-20), rest(100-200), normal, rest; none after the last
    assert 220 <= clock.slept <= 440
    c = storage.broadcast_counts(bid)
    assert c["sent"] == 5 and c["pending"] == 0 and c["skipped"] == 1
    assert [e["type"] for e in ev if e["type"] in ("sent", "finished")] == ["sent"] * 5 + ["finished"]


def test_resume_never_double_sends(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"], people["Cat"]], confirmed=True)
    storage.record_delivery(bid, people["Ann"], "sent")  # sent before a crash
    client = FakeClient()
    run(make_runner(storage, client, bid, Clock()).run())
    assert [cid for cid, _ in client.sent] == [people["Bob"], people["Cat"]]


def test_recipient_error_continues(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"], people["Cat"]], confirmed=True)
    client = FakeClient({"Bob": [RecipientError("blocked")]})
    assert run(make_runner(storage, client, bid, Clock()).run()) == "completed"
    d = {r["first_name"]: r for r in storage.deliveries(bid)}
    assert d["Bob"]["status"] == "failed" and d["Bob"]["error"] == "blocked"
    assert d["Ann"]["status"] == d["Cat"]["status"] == "sent"


def test_floodwait_short_is_waited_and_retried(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"]], confirmed=True)
    client, clock = FakeClient({"Ann": [FloodWait(30)]}), Clock()
    assert run(make_runner(storage, client, bid, clock).run()) == "completed"
    assert len(client.sent) == 1 and clock.slept >= 35


def test_floodwait_long_pauses(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"]], confirmed=True)
    client = FakeClient({"Ann": [FloodWait(5000)]})
    assert run(make_runner(storage, client, bid, Clock()).run()) == "paused"
    assert storage.broadcast_counts(bid)["pending"] == 2 and client.sent == []


def test_peer_flood_stops_everything_and_locks(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"], people["Cat"]], confirmed=True)
    client = FakeClient({"Bob": [PeerFlood()]})
    ev = []
    assert run(make_runner(storage, client, bid, Clock(), ev).run()) == "stopped"
    assert len(client.sent) == 1
    assert storage.broadcast_counts(bid)["pending"] == 2  # Bob & Cat remain unsent, not failed
    assert storage.peer_flood_lockout() is not None
    assert any(e["type"] == "alert" for e in ev)
    # any new run refuses while locked
    bid2, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "y", [people["Cat"]], confirmed=True)
    c2 = FakeClient()
    assert run(make_runner(storage, c2, bid2, Clock()).run()) == "paused" and c2.sent == []


def test_account_restricted_stops(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"]], confirmed=True)
    client = FakeClient({"Ann": [AccountRestricted("UserDeactivatedBanError")]})
    assert run(make_runner(storage, client, bid, Clock()).run()) == "stopped"
    assert client.sent == []


def test_daily_cap_waits(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"], people["Cat"]], confirmed=True)
    client = FakeClient()
    assert run(make_runner(storage, client, bid, Clock(), daily_cap=2).run()) == "waiting_daily_cap"
    assert len(client.sent) == 2 and storage.broadcast_counts(bid)["pending"] == 1


def test_opt_out_mid_run_is_respected(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"], people["Cat"]], confirmed=True)

    class OptOutClient(FakeClient):
        async def send(self, contact, *a):
            r = await super().send(contact, *a)
            if contact.first_name == "Ann":
                storage.mark_opted_out(people["Bob"], "STOP")  # Bob replies STOP while we're sending
            return r

    client = OptOutClient()
    run(make_runner(storage, client, bid, Clock()).run())
    assert [cid for cid, _ in client.sent] == [people["Ann"], people["Cat"]]


def test_optional_yes_only_mode_rechecked_mid_run(storage, people):
    storage.set_setting("require_subscribed", 1)
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"]], confirmed=True)
    storage.clear_consent(people["Bob"])
    client = FakeClient()
    run(make_runner(storage, client, bid, Clock()).run())
    assert [cid for cid, _ in client.sent] == [people["Ann"]]
    assert storage.delivery_status(bid, people["Bob"]) == "skipped"


def test_cancel(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"], people["Cat"]], confirmed=True)
    client, clock = FakeClient(), Clock()
    runner = make_runner(storage, client, bid, clock)

    async def go():
        task = asyncio.create_task(runner.run())
        while len(client.sent) < 1:
            await asyncio.sleep(0)
        runner.cancel()
        return await task

    assert run(go()) == "cancelled"
    assert len(client.sent) == 1
    c = storage.broadcast_counts(bid)
    assert c["pending"] == 0 and c["skipped"] >= 2


def test_pause_and_resume(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Bob"]], confirmed=True)
    client, clock = FakeClient(), Clock()
    runner = make_runner(storage, client, bid, clock)

    async def go():
        task = asyncio.create_task(runner.run())
        while len(client.sent) < 1:
            await asyncio.sleep(0)
        runner.pause()
        before = clock.slept
        for _ in range(200):
            await asyncio.sleep(0)
        assert len(client.sent) == 1 and clock.slept > before  # still waiting while paused
        runner.resume()
        return await task

    assert run(go()) == "completed" and len(client.sent) == 2


def test_unknown_errors_pause_after_streak(storage):
    ids = []
    for i in range(7):
        cid = storage.upsert_telegram_contact(5000 + i, f"P{i}")
        storage.mark_subscribed(cid, "yes")
        ids.append(cid)
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", ids, confirmed=True)
    client = FakeClient({f"P{i}": [ConnectionError("net down")] for i in range(7)})
    assert run(make_runner(storage, client, bid, Clock()).run()) == "paused"
    c = storage.broadcast_counts(bid)
    assert c["failed"] == 5 and c["pending"] == 2


def test_invite_marks_invited_once(storage, people):
    bid, queued, _ = storage.create_broadcast(KIND_INVITE, "Hi {first_name}, reply YES", people.values(), confirmed=True)
    client = FakeClient()
    run(make_runner(storage, client, bid, Clock()).run())
    assert sorted(t for _, t in client.sent) == ["Hi Dan, reply YES", "Hi Eve, reply YES"]
    assert storage.get_contact(people["Dan"]).invited_at
    _, q2, _ = storage.create_broadcast(KIND_INVITE, "Hi again", [people["Dan"], people["Eve"]], confirmed=True)
    assert q2 == 0


def test_render_fallback(storage):
    cid = storage.upsert_telegram_contact(9, "", "", "anon")
    assert render("Hi {first_name}", storage.get_contact(cid)) == "Hi there"


def test_runner_refuses_unconfirmed_broadcast(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"]], confirmed=True)
    with storage.tx() as c:   # simulate a queue that never went through Preview -> Send
        c.execute("UPDATE broadcasts SET confirmed_at='' WHERE id=?", (bid,))
    client = FakeClient()
    assert run(make_runner(storage, client, bid, Clock()).run()) == "cancelled"
    assert client.sent == []


def test_chat_closed_mid_run_is_skipped(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Ann"], people["Dan"]], confirmed=True)
    storage.mark_open_dialogs([1001])  # only Ann's chat still exists
    client = FakeClient()
    run(make_runner(storage, client, bid, Clock()).run())
    assert [cid for cid, _ in client.sent] == [people["Ann"]]
    assert storage.delivery_status(bid, people["Dan"]) == "skipped"


def test_send_updates_last_out(storage, people):
    bid, _, _ = storage.create_broadcast(KIND_ANNOUNCEMENT, "x", [people["Dan"]], confirmed=True)
    assert storage.get_contact(people["Dan"]).last_out_at == ""
    run(make_runner(storage, FakeClient(), bid, Clock()).run())
    c = storage.get_contact(people["Dan"])
    assert c.last_out_at and c.last_msg_at == c.last_out_at
