"""Turn incoming replies into consent changes (shared by live listener and refresh scan)."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from .keywords import classify_reply
from .storage import STATUS_NONE, STATUS_OPTED_OUT, STATUS_SUBSCRIBED, Storage, iso, parse_iso, utcnow

log = logging.getLogger("tgb.consent")

OPTED_OUT = "opted_out"
SUBSCRIBED = "subscribed"
DECLINED = "declined"


def process_reply(storage: Storage, contact_id: int, text: str,
                  msg_date: Optional[datetime] = None) -> Optional[str]:
    """Apply a reply from a contact. Returns the action taken, or None.

    * STOP/UNSUBSCRIBE from anyone -> opted out (unless the message predates their latest consent).
    * YES from someone with an outstanding permission request -> subscribed (source recorded).
    * NO from someone with an outstanding permission request -> opted out (declined).
    """
    c = storage.get_contact(contact_id)
    if c is None:
        return None
    kind = classify_reply(text)
    if kind is None:
        return None
    when = msg_date or utcnow()
    snippet = (text or "").strip().replace("\n", " ")[:40]

    if kind == "stop":
        if c.status == STATUS_OPTED_OUT:
            return None
        consent_at = parse_iso(c.consent_at)
        if consent_at and when <= consent_at:
            return None  # old STOP from before they re-subscribed
        storage.mark_opted_out(contact_id, reason=f'Replied "{snippet}"', method="auto-reply", at=when)
        return OPTED_OUT

    invited_at = parse_iso(c.invited_at)
    outstanding = c.status == STATUS_NONE and invited_at is not None and when > invited_at
    if not outstanding:
        return None
    if kind == "yes":
        storage.mark_subscribed(contact_id, source=f'Replied "{snippet}" to permission request sent {iso(invited_at)}',
                                method="reply-yes", at=when)
        return SUBSCRIBED
    if kind == "decline":
        storage.mark_opted_out(contact_id, reason=f'Declined permission request: "{snippet}"',
                               method="reply-no", at=when)
        return DECLINED
    return None


__all__ = ["process_reply", "OPTED_OUT", "SUBSCRIBED", "DECLINED", "STATUS_SUBSCRIBED"]
