"""CSV export/import of the subscriber list ("Backup my network")."""
from __future__ import annotations

import csv
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .storage import (STATUS_NONE, STATUS_OPTED_OUT, STATUS_SUBSCRIBED, Storage, iso, normalize_phone,
                      normalize_username, parse_iso, utcnow)

log = logging.getLogger("tgb.csv")

FIELDS = [
    "first_name", "last_name", "telegram_username", "telegram_id", "phone", "email", "other_contact",
    "status", "consent_source", "consent_method", "consent_at", "opted_out_at", "opt_out_reason",
    "invited_at", "notes",
]


def export_csv(storage: Storage, path: str | Path, statuses: Optional[set[str]] = None) -> int:
    """Write contacts to CSV (UTF-8 with BOM so Excel opens it correctly). Returns row count."""
    n = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for c in storage.list_contacts():
            if statuses and c.status not in statuses:
                continue
            w.writerow({
                "first_name": c.first_name, "last_name": c.last_name,
                "telegram_username": ("@" + c.username) if c.username else "",
                "telegram_id": c.tg_id or "", "phone": c.phone, "email": c.email,
                "other_contact": c.other_contact, "status": c.status,
                "consent_source": c.consent_source, "consent_method": c.consent_method,
                "consent_at": c.consent_at, "opted_out_at": c.opted_out_at,
                "opt_out_reason": c.opt_out_reason, "invited_at": c.invited_at, "notes": c.notes,
            })
            n += 1
    log.info("exported %d contacts to %s", n, path)
    return n


def backup_network(storage: Storage, folder: str | Path) -> Path:
    """One-click backup: everyone who is subscribed or has not opted out, with consent records."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"telegram-network-backup-{utcnow().astimezone().strftime('%Y-%m-%d_%H%M')}.csv"
    export_csv(storage, path)
    storage.set_setting("last_backup_at", iso(utcnow()))
    return path


@dataclass
class ImportResult:
    added: int = 0
    updated: int = 0
    subscribed: int = 0
    opted_out: int = 0
    errors: list[str] = field(default_factory=list)


def import_csv(storage: Storage, path: str | Path, default_source: str = "") -> ImportResult:
    """Import/merge contacts. Matches by telegram_id, then username, then phone.

    Consent is only recorded for rows with status=subscribed AND a consent_source
    (or a default_source supplied by the user). Opt-outs are always honored and
    never overwritten by an import.
    """
    res = ImportResult()
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            res.errors.append("File has no header row")
            return res
        for lineno, row in enumerate(reader, start=2):
            try:
                row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
                username = normalize_username(row.get("telegram_username") or row.get("username", ""))
                phone = normalize_phone(row.get("phone", ""))
                tg_raw = row.get("telegram_id", "")
                tg_id = int(tg_raw) if tg_raw.lstrip("-").isdigit() else None
                if not (username or phone or tg_id or row.get("email") or row.get("other_contact")):
                    res.errors.append(f"line {lineno}: no username, phone, Telegram ID, email or other contact")
                    continue
                existing = storage.find_contact(tg_id=tg_id, username=username, phone=phone)
                details = {k: row.get(k, "") for k in ("first_name", "last_name", "email", "other_contact", "notes")}
                if existing:
                    cid = existing.id
                    upd = {k: v for k, v in details.items() if v}
                    if username:
                        upd["username"] = username
                    if phone:
                        upd["phone"] = phone
                    storage.update_contact_details(cid, **upd)
                    res.updated += 1
                else:
                    cid = storage.add_manual_contact(username=username, phone=phone, tg_id=tg_id, **details)
                    res.added += 1
                current = storage.get_contact(cid)
                status = (row.get("status") or "").lower()
                if status == STATUS_OPTED_OUT and current.status != STATUS_OPTED_OUT:
                    storage.mark_opted_out(cid, reason=row.get("opt_out_reason") or "imported opt-out",
                                           method="csv-import", at=parse_iso(row.get("opted_out_at", "")))
                    res.opted_out += 1
                elif status == STATUS_SUBSCRIBED and current.status == STATUS_NONE:
                    source = row.get("consent_source") or default_source
                    if source:
                        storage.mark_subscribed(cid, source=source,
                                                method=row.get("consent_method") or "csv-import",
                                                at=parse_iso(row.get("consent_at", "")))
                        res.subscribed += 1
                    else:
                        res.errors.append(f"line {lineno}: marked subscribed but no consent_source; left as not subscribed")
                if row.get("invited_at") and not current.invited_at:
                    when = parse_iso(row["invited_at"])
                    if when:
                        storage.mark_invited(cid, at=when)
            except Exception as e:  # keep going; report per line
                log.exception("import error line %s", lineno)
                res.errors.append(f"line {lineno}: {e}")
    log.info("import: %s", res)
    return res
