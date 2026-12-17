"""v1.1.6: recipients that Telethon can't identify (ValueError) are resolved via the saved access_hash,
and people who failed that way can be retried without double-sending."""
import asyncio
from types import SimpleNamespace

import pytest

from tgbroadcast.sender import RecipientError
from tgbroadcast.storage import Storage
from tgbroadcast.telegram_service import TelegramService
from tgbroadcast.secrets_store import MemoryKeyring, SecretStore


class FakeClient:
    def __init__(self, dialogs=(), known=None, stale_hashes=()):
        self._dialogs = list(dialogs)
        self.known = dict(known or {})
        self.stale = set(stale_hashes)
        self.sent = []
        self.dialog_loads = 0
        self.cache = set()

    async def iter_dialogs(self):
        self.dialog_loads += 1
        for d in self._dialogs:
            self.cache.add(d.entity.id)      # loading dialogs fills Telethon's in-memory cache
            yield d

    async def get_input_entity(self, ident):
        if isinstance(ident, int) and ident in self.known and ident in self.cache:
            return ("peer", ident)
        raise ValueError("Could not find the input entity for %r" % (ident,))

    async def send_message(self, peer, text, **kw):
        from telethon import types
        if isinstance(peer, types.InputPeerUser):
            if peer.access_hash in self.stale or self.known.get(peer.user_id) != peer.access_hash:
                raise ValueError("Could not find the input entity")
            self.sent.append(peer.user_id)
        else:
            self.sent.append(peer[1])
        return SimpleNamespace(id=len(self.sent))


def dlg(uid, h, name="P"):
    ent = SimpleNamespace(id=uid, access_hash=h, first_name=name, last_name="", username="", phone="",
                          bot=False, is_self=False, deleted=False, support=False)
    return SimpleNamespace(entity=ent, is_user=True, message=None)


def make(storage, client):
    s = TelegramService(storage, SecretStore(backend=MemoryKeyring()), worker=SimpleNamespace())
    s.client = client
    return s


def add(storage, uid, name="Ann"):
    cid = storage.upsert_telegram_contact(uid, name, "", "", "")
    return storage.get_contact(cid)


def test_access_hash_saved_from_dialogs_and_survives_restart(storage):
    c = add(storage, 101)
    svc = make(storage, FakeClient([dlg(101, 555)]))
    asyncio.run(svc.sync_dialogs())
    assert storage.get_access_hash(c.id) == 555


def test_send_works_with_empty_entity_cache_when_hash_is_saved(storage):
    c = add(storage, 101)
    storage.set_access_hash(c.id, 555)
    client = FakeClient(known={101: 555})
    svc = make(storage, client)
    asyncio.run(svc.send(storage.get_contact(c.id), "hi"))
    assert client.sent == [101]


def test_without_hash_and_empty_cache_reload_dialogs_then_send(storage):
    c = add(storage, 102)
    client = FakeClient([dlg(102, 777)], known={102: 777})
    svc = make(storage, client)
    asyncio.run(svc.send(storage.get_contact(c.id), "hi"))
    assert client.sent == [102] and client.dialog_loads >= 1
    assert storage.get_access_hash(c.id) == 777


def test_unresolvable_person_gets_clear_message(storage):
    c = add(storage, 103)
    client = FakeClient([], known={})
    svc = make(storage, client)
    with pytest.raises(RecipientError) as ei:
        asyncio.run(svc.send(storage.get_contact(c.id), "hi"))
    msg = str(ei.value)
    assert "Can't reach this person (ValueError)" in msg and "Refresh from Telegram" in msg
    assert client.sent == []


def test_stale_hash_is_refreshed_and_retried_once(storage):
    c = add(storage, 104)
    storage.set_access_hash(c.id, 1)
    client = FakeClient([dlg(104, 999)], known={104: 999}, stale_hashes={1})
    svc = make(storage, client)
    asyncio.run(svc.send(storage.get_contact(c.id), "hi"))
    assert client.sent == [104]
    assert storage.get_access_hash(c.id) == 999


def test_warm_cache_saves_hashes(storage):
    c = add(storage, 105)
    svc = make(storage, FakeClient([dlg(105, 42)]))
    assert asyncio.run(svc.warm_entity_cache()) == 1
    assert storage.get_access_hash(c.id) == 42


def test_retry_requeues_only_valueerror_failures(storage):
    ids = [add(storage, 200 + i, "P%d" % i).id for i in range(4)]
    bid, _, _ = storage.create_broadcast("announcement", "hello", ids, confirmed=True)
    storage.record_delivery(bid, ids[0], "sent")
    storage.record_delivery(bid, ids[1], "failed", "Can't reach this person (ValueError): x")
    storage.record_delivery(bid, ids[2], "failed", "This person has blocked you")
    storage.record_delivery(bid, ids[3], "failed", "Can't reach this person (ValueError)")
    assert storage.count_unreachable(bid) == 2
    assert storage.requeue_unreachable(bid) == 2
    st = {i: storage.delivery_status(bid, i) for i in ids}
    assert st[ids[0]] == "sent"
    assert st[ids[1]] == "pending" and st[ids[3]] == "pending"
    assert st[ids[2]] == "failed"
    assert storage.count_unreachable(bid) == 0


def test_old_database_gets_access_hash_column(tmp_path):
    import sqlite3
    p = tmp_path / "o.db"
    s = Storage(p); s.close()
    con = sqlite3.connect(p); con.execute("ALTER TABLE contacts DROP COLUMN access_hash"); con.commit(); con.close()
    s = Storage(p)
    c = add(s, 300)
    assert s.get_access_hash(c.id) is None
    s.close()
