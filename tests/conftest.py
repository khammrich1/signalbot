import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("TGB_HOME", str(tmp_path / "home"))
    yield


@pytest.fixture
def storage(tmp_path):
    from tgbroadcast.storage import Storage
    s = Storage(tmp_path / "t.db")
    yield s
    s.close()


@pytest.fixture
def people(storage):
    """3 subscribed, 2 known-chat-only, 1 opted out."""
    ids = {}
    for i, name in enumerate(["Ann", "Bob", "Cat", "Dan", "Eve", "Fay"], start=1):
        ids[name] = storage.upsert_telegram_contact(1000 + i, name, "", name.lower() + "_u", "")
    for n in ("Ann", "Bob", "Cat"):
        storage.mark_subscribed(ids[n], source="said yes in chat 11/20")
    storage.mark_opted_out(ids["Fay"], reason="asked")
    return ids
