"""TelegramService with a mocked Telethon client (no network)."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from telethon import errors as te

from tgbroadcast.secrets_store import API_HASH, SESSION, MemoryKeyring, SecretStore
from tgbroadcast.sender import AccountRestricted, FloodWait, PeerFlood, RecipientError
from tgbroadcast.telegram_service import LoginError, TelegramService


class FakeTelethon:
    def __init__(self, raise_on_send=None, dialogs=()):
        self.calls = []
        self.raise_on_send = raise_on_send
        self._dialogs = dialogs
        self.their_last = {}

    async def get_input_entity(self, ident):
        if ident == "unknown":
            raise ValueError("Could not find the input entity")
        return ("peer", ident)

    async def send_message(self, peer, text, **kw):
        if self.raise_on_send:
            raise self.raise_on_send
        self.calls.append(("msg", peer, text, kw))
        return SimpleNamespace(id=len(self.calls))

    async def send_file(self, peer, path, caption=None, **kw):
        if self.raise_on_send:
            raise self.raise_on_send
        self.calls.append(("file", peer, caption, kw))
        return SimpleNamespace(id=len(self.calls))

    async def iter_dialogs(self):
        for d in self._dialogs:
            yield d

    async def get_messages(self, ent, limit=1, from_user=None):
        self.calls.append(("lookup", ent.id, None, {}))
        when = self.their_last.get(ent.id)
        return [SimpleNamespace(date=when)] if when else []


def user(uid, first, username="", bot=False, is_self=False):
    return SimpleNamespace(id=uid, first_name=first, last_name="", username=username, phone="",
                           bot=bot, is_self=is_self, deleted=False, support=False)


def dialog(ent, is_user=True, msg=None):
    return SimpleNamespace(entity=ent, is_user=is_user, message=msg)


@pytest.fixture
def svc(storage):
    s = TelegramService(storage, SecretStore(backend=MemoryKeyring()), worker=SimpleNamespace())
    return s


def contact(storage, **kw):
    cid = storage.upsert_telegram_contact(kw.get("tg_id", 77), "Ann", "", kw.get("username", ""))
    return storage.get_contact(cid)


def run(c):
    return asyncio.run(c)


def test_api_credentials_validation_and_storage(svc, storage):
    with pytest.raises(LoginError):
        svc.save_api_credentials("abc", "0" * 32)
    with pytest.raises(LoginError):
        svc.save_api_credentials("123", "short")
    svc.save_api_credentials(" 123 ", "a" * 32)
    assert storage.get_setting("api_id") == "123"
    assert svc.secrets.get(API_HASH) == "a" * 32
    # the hash is not in the SQLite file
    assert all("a" * 32 not in str(v) for v in storage._q("SELECT value FROM settings"))
    assert svc.has_saved_credentials()


def test_send_text_and_media(svc, storage, tmp_path):
    svc.client = FakeTelethon()
    c = contact(storage)
    f = tmp_path / "a.mp4"; f.write_bytes(b"x")
    run(svc.send(c, "hello"))
    run(svc.send(c, "cap", str(f), "video"))
    run(svc.send(c, "doc", str(f), "file"))
    run(svc.send(c, "x" * 2000, str(f), "image"))  # long caption -> file then separate text
    kinds = [(k, kw) for k, _, _, kw in svc.client.calls]
    assert kinds[0][0] == "msg"
    assert kinds[1] == ("file", {"supports_streaming": True})
    assert kinds[2] == ("file", {"force_document": True})
    assert [k for k, _ in kinds[3:]] == ["file", "msg"]
    assert svc.client.calls[3][2] is None  # no caption on the file


def test_resolve_falls_back_to_username(svc, storage):
    svc.client = FakeTelethon()
    cid = storage.add_manual_contact(username="someone")
    run(svc.send(storage.get_contact(cid), "hi"))
    assert svc.client.calls[0][1] == ("peer", "someone")


@pytest.mark.parametrize("exc,expected", [
    (te.FloodWaitError(None, capture=42), FloodWait),
    (te.PeerFloodError(None), PeerFlood),
    (te.UserIsBlockedError(None), RecipientError),
    (te.UserPrivacyRestrictedError(None), RecipientError),
    (te.InputUserDeactivatedError(None), RecipientError),
    (te.UserDeactivatedBanError(None), AccountRestricted),
    (te.AuthKeyUnregisteredError(None), AccountRestricted),
])
def test_error_mapping(svc, storage, exc, expected):
    svc.client = FakeTelethon(raise_on_send=exc)
    with pytest.raises(expected) as ei:
        run(svc.send(contact(storage), "hi"))
    if expected is FloodWait:
        assert ei.value.seconds == 42


def test_sync_dialogs_filters_and_scans_replies(svc, storage):
    now = datetime.now(timezone.utc)
    # Pre-existing subscriber who later replied STOP
    sid = storage.upsert_telegram_contact(2, "Sub")
    storage.mark_subscribed(sid, "yes", at=now - timedelta(days=2))
    stop_msg = SimpleNamespace(id=9, out=False, message="STOP", date=now - timedelta(hours=1))
    svc.client = FakeTelethon(dialogs=[
        dialog(user(1, "Real", "real")),
        dialog(user(2, "Sub"), msg=stop_msg),
        dialog(user(3, "Bot", bot=True)),
        dialog(user(4, "Me", is_self=True)),
        dialog(SimpleNamespace(id=5), is_user=False),  # group/channel
    ])
    r = run(svc.sync_dialogs())
    assert r["added"] == 1 and r["opted_out"] == 1 and r["open"] == 2
    names = {c.first_name: c.status for c in storage.list_contacts()}
    assert names == {"Real": "none", "Sub": "opted_out"}


def test_session_saved_only_in_keyring(svc, storage):
    svc.client = SimpleNamespace(session=SimpleNamespace(save=lambda: "SESSIONSTRING"),
                                 add_event_handler=lambda *a, **k: None)
    svc._after_login()
    assert svc.secrets.get(SESSION) == "SESSIONSTRING"


def test_sync_records_stale_times_and_excludes_service_accounts(svc, storage, monkeypatch):
    monkeypatch.setattr(TelegramService, "LOOKUP_PAUSE", 0)
    now = datetime.now(timezone.utc)
    mine = SimpleNamespace(id=50, out=True, message="following up?", date=now - timedelta(days=3))
    theirs = SimpleNamespace(id=60, out=False, message="thanks!", date=now - timedelta(days=8))
    fake = FakeTelethon(dialogs=[
        dialog(user(10, "Ghost"), msg=mine),          # my message last -> look up their last reply
        dialog(user(11, "Chatty"), msg=theirs),       # their message last -> no lookup needed
        dialog(user(777000, "Telegram")),             # official notifications account
        dialog(SimpleNamespace(id=12, first_name="Del", last_name="", username="", phone="", bot=False,
                               is_self=False, deleted=True, support=False)),
        dialog(SimpleNamespace(id=13, first_name="Sup", last_name="", username="", phone="", bot=False,
                               is_self=False, deleted=False, support=True)),
    ])
    fake.their_last[10] = now - timedelta(days=40)
    svc.client = fake
    r = run(svc.sync_dialogs())
    assert r["open"] == 2
    g, c = storage.find_contact(tg_id=10), storage.find_contact(tg_id=11)
    assert (now - datetime.fromisoformat(g.last_in_at)).days == 40
    assert (now - datetime.fromisoformat(g.last_out_at)).days == 3
    assert (now - datetime.fromisoformat(c.last_in_at)).days == 8 and c.last_out_at == ""
    assert storage.find_contact(tg_id=777000) is None
    lookups = [x for x in fake.calls if x[0] == "lookup"]
    assert len(lookups) == 1
    # second sync with no new messages: no repeated lookups
    run(svc.sync_dialogs())
    assert len([x for x in fake.calls if x[0] == "lookup"]) == 1


def test_sync_marks_deleted_chats_closed(svc, storage):
    storage.upsert_telegram_contact(99, "Gone")
    svc.client = FakeTelethon(dialogs=[dialog(user(1, "Real"))])
    r = run(svc.sync_dialogs())
    assert r["closed"] == 1
    assert [c.first_name for c in storage.open_chats()] == ["Real"]


def test_lookup_floodwait_stops_lookups_but_sync_finishes(svc, storage, monkeypatch):
    monkeypatch.setattr(TelegramService, "LOOKUP_PAUSE", 0)
    now = datetime.now(timezone.utc)

    class Flaky(FakeTelethon):
        async def get_messages(self, ent, limit=1, from_user=None):
            self.calls.append(("lookup", ent.id, None, {}))
            raise te.FloodWaitError(None, capture=30)

    out = lambda i: SimpleNamespace(id=i, out=True, message="hi", date=now)  # noqa: E731
    svc.client = Flaky(dialogs=[dialog(user(1, "A"), msg=out(1)), dialog(user(2, "B"), msg=out(2))])
    r = run(svc.sync_dialogs())
    assert r["open"] == 2
    assert len([x for x in svc.client.calls if x[0] == "lookup"]) == 1  # stopped after first FloodWait
