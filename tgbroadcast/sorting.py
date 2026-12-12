"""Sort options for the recipient lists on the Send announcement and Ask for permission tabs.

The order of the list is also the order messages are sent in (ordered_selection follows it).
"""
from __future__ import annotations

from .storage import parse_iso

SORT_RECENT_ACTIVITY = "recent_activity"
SORT_OLDEST_ACTIVITY = "oldest_activity"
SORT_RECENT_REPLY = "recent_reply"
SORT_LONGEST_NO_REPLY = "longest_no_reply"
SORT_NAME_AZ = "name_az"
SORT_NAME_ZA = "name_za"

SORT_OPTIONS = [
    (SORT_RECENT_ACTIVITY, "Most recent activity (newest first)"),
    (SORT_OLDEST_ACTIVITY, "Oldest activity first"),
    (SORT_RECENT_REPLY, "Most recent reply from them"),
    (SORT_LONGEST_NO_REPLY, "Longest since they replied"),
    (SORT_NAME_AZ, "Name (A → Z)"),
    (SORT_NAME_ZA, "Name (Z → A)"),
]
DEFAULT_SORT = SORT_NAME_AZ     # same order as earlier versions


def _ts(value: str):
    dt = parse_iso(value) if value else None
    return dt.timestamp() if dt else None


def _name(c) -> str:
    return (c.display_name or "").casefold()


def sort_contacts(contacts, key: str) -> list:
    """Return contacts sorted by one of SORT_OPTIONS. Unknown/missing dates go last (except
    'Longest since they replied', where people who never replied come first)."""
    items = list(contacts)
    if key == SORT_NAME_ZA:
        return sorted(items, key=_name, reverse=True)
    if key in (SORT_RECENT_ACTIVITY, SORT_OLDEST_ACTIVITY, SORT_RECENT_REPLY, SORT_LONGEST_NO_REPLY):
        attr = "last_msg_at" if key in (SORT_RECENT_ACTIVITY, SORT_OLDEST_ACTIVITY) else "last_in_at"
        newest_first = key in (SORT_RECENT_ACTIVITY, SORT_RECENT_REPLY)
        never_first = key == SORT_LONGEST_NO_REPLY

        def k(c):
            t = _ts(getattr(c, attr, ""))
            if t is None:
                return (0 if never_first else 1, 0.0, _name(c))
            return (1 if never_first else 0, -t if newest_first else t, _name(c))
        return sorted(items, key=k)
    return sorted(items, key=_name)      # name A-Z (default)
