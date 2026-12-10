from datetime import timedelta

from tgbroadcast.consent import DECLINED, OPTED_OUT, SUBSCRIBED, process_reply
from tgbroadcast.keywords import classify_reply
from tgbroadcast.storage import STATUS_NONE, STATUS_OPTED_OUT, STATUS_SUBSCRIBED, utcnow


def test_classify():
    for t in ["STOP", "stop", "Stop.", "unsubscribe", "Opt out", "STOP please", "pls stop"]:
        assert classify_reply(t) == "stop", t
    for t in ["YES", "yes!", "Yes please", "y", "ok", "Sure", "👍", "keep me on"]:
        assert classify_reply(t) == "yes", t
    for t in ["no", "No thanks", "nope"]:
        assert classify_reply(t) == "decline", t
    for t in ["", "hello", "when does the sale end?", "yes " + "x" * 80,
              "I can't stop thinking about the sale but anyway " * 2]:
        assert classify_reply(t) is None, t
    assert classify_reply("yes stop") == "stop"  # opt-out wins


def test_stop_from_anyone(storage, people):
    assert process_reply(storage, people["Ann"], "STOP") == OPTED_OUT
    assert storage.get_contact(people["Ann"]).status == STATUS_OPTED_OUT
    assert process_reply(storage, people["Ann"], "STOP") is None  # idempotent


def test_old_stop_does_not_undo_new_consent(storage, people):
    old = utcnow() - timedelta(days=3)
    assert process_reply(storage, people["Ann"], "stop", msg_date=old) is None
    assert storage.get_contact(people["Ann"]).status == STATUS_SUBSCRIBED


def test_yes_only_counts_after_invite(storage, people):
    dan = people["Dan"]
    assert process_reply(storage, dan, "yes") is None  # never asked -> ignore
    storage.mark_invited(dan, at=utcnow() - timedelta(minutes=5))
    assert process_reply(storage, dan, "Yes please") == SUBSCRIBED
    c = storage.get_contact(dan)
    assert c.status == STATUS_SUBSCRIBED and c.consent_method == "reply-yes" and "permission request" in c.consent_source


def test_no_after_invite_is_decline(storage, people):
    eve = people["Eve"]
    assert process_reply(storage, eve, "no") is None  # "no" in normal chat does nothing
    storage.mark_invited(eve, at=utcnow() - timedelta(minutes=5))
    assert process_reply(storage, eve, "no thanks") == DECLINED
    assert storage.get_contact(eve).status == STATUS_OPTED_OUT


def test_yes_before_invite_timestamp_ignored(storage, people):
    dan = people["Dan"]
    storage.mark_invited(dan)
    assert process_reply(storage, dan, "yes", msg_date=utcnow() - timedelta(days=1)) is None
    assert storage.get_contact(dan).status == STATUS_NONE
