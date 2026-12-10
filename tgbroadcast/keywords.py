"""Classify short replies as opt-out (STOP) or opt-in (YES).

Deliberately strict: only short replies that clearly mean stop/yes are acted on.
Opt-out wins whenever both appear (the safe direction).
"""
from __future__ import annotations

import re
from typing import Optional

# Strong opt-out words: acted on from ANY contact at any time.
STOP_PHRASES = {
    "STOP", "STOP ALL", "STOPALL", "UNSUBSCRIBE", "UNSUB", "OPT OUT", "OPTOUT", "OPT-OUT",
    "REMOVE ME", "DONT MESSAGE ME", "DO NOT MESSAGE ME",
}
# Weak "no" replies: only meaningful as an answer to a permission request ("decline").
DECLINE_PHRASES = {"NO", "NO THANKS", "NO THANK YOU", "NOPE", "NAH", "REMOVE", "CANCEL", "NOT INTERESTED"}
STOP_PREFIXES = ("STOP ", "UNSUBSCRIBE", "OPT OUT", "REMOVE ME")
STOP_TOKENS = {"STOP", "UNSUBSCRIBE", "UNSUB", "OPTOUT"}

YES_PHRASES = {
    "YES", "Y", "YES PLEASE", "YEA", "YEAH", "YEP", "YUP", "OK", "OKAY", "SURE", "SUBSCRIBE",
    "START", "IM IN", "I AM IN", "IN", "ADD ME", "KEEP ME", "KEEP ME ON", "OF COURSE",
    "ABSOLUTELY", "DEFINITELY", "SURE THING", "PLEASE DO",
}
YES_PREFIXES = ("YES ", "YES,", "YEAH ", "YEP ", "SURE ", "OK ", "KEEP ME ")
MAX_LEN = 60  # long messages are conversations, not keyword replies


def normalize(text: str) -> str:
    t = (text or "").upper().replace("’", "'").replace("'", "")
    t = re.sub(r"[^A-Z0-9 ,\-]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" ,.-")
    return t


def classify_reply(text: str) -> Optional[str]:
    """Return 'stop', 'decline', 'yes' or None.

    'stop' = clear unsubscribe from anyone. 'decline'/'yes' should only be acted on
    when the sender has an outstanding permission request.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    if raw in ("👍", "✅", "👌", "🙋", "🙋‍♂️", "🙋‍♀️"):
        return "yes"
    t = normalize(raw)
    if not t:
        return None
    tokens = set(re.split(r"[ ,]+", t))
    if t in STOP_PHRASES or t.startswith(STOP_PREFIXES) or (len(raw) <= MAX_LEN and tokens & STOP_TOKENS):
        return "stop"
    if len(raw) > MAX_LEN:
        return None
    if t in DECLINE_PHRASES or t.replace(",", "") in DECLINE_PHRASES:
        return "decline"
    if t in YES_PHRASES or t.startswith(YES_PREFIXES) or t.replace(",", "") in YES_PHRASES:
        return "yes"
    return None
