"""Hot vs Cold: has this person ever messaged the account?

* HOT     = they have sent the account at least one message (we have a "last reply from them" time).
* COLD    = they never have, and we confirmed it (the reply lookup ran, or the chat is empty).
* UNKNOWN = we don't know yet. The lookup of their last reply was skipped (Telegram asked us to wait,
            i.e. FloodWait) or failed, or the chats haven't been refreshed since this version was
            installed. Unknown people are never silently counted as Cold: "Hot only" and "Cold only"
            leave them out, "All" shows them labelled "Unknown", and the next refresh tries again.
"""
from __future__ import annotations

from typing import Iterable

from .storage import Contact

HOT, COLD, UNKNOWN = "hot", "cold", "unknown"

H_ALL = "all"
H_HOT = "hot"
H_COLD = "cold"
HOTCOLD_OPTIONS = [(H_ALL, "All"), (H_HOT, "Hot only"), (H_COLD, "Cold only")]

TOOLTIP = ("Hot = they've messaged you before. Cold = they never have. "
           "Telegram is much stricter about messaging Cold contacts.\n"
           "Unknown = the app couldn't check yet (Telegram asked it to wait during a refresh). "
           "Unknown people are left out of \"Hot only\" and \"Cold only\"; click Refresh from Telegram to check them.")

LABELS = {HOT: "Hot", COLD: "Cold", UNKNOWN: "Unknown"}


def classify(c: Contact) -> str:
    if c.last_in_at:
        return HOT
    if getattr(c, "reply_checked", 0):
        return COLD
    return UNKNOWN


def label(c: Contact) -> str:
    return LABELS[classify(c)]


def apply_hotcold(contacts: Iterable[Contact], choice: str) -> list[Contact]:
    contacts = list(contacts)
    if choice in (None, "", H_ALL):
        return contacts
    if choice not in (H_HOT, H_COLD):
        raise ValueError(f"unknown Hot/Cold choice {choice}")
    return [c for c in contacts if classify(c) == choice]


def counts(contacts: Iterable[Contact]) -> dict[str, int]:
    out = {HOT: 0, COLD: 0, UNKNOWN: 0}
    for c in contacts:
        out[classify(c)] += 1
    return out


def counts_text(contacts: Iterable[Contact]) -> str:
    n = counts(contacts)
    txt = f"Hot {n[HOT]} · Cold {n[COLD]}"
    if n[UNKNOWN]:
        txt += f" · Unknown {n[UNKNOWN]}"
    return txt
